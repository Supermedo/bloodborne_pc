// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "bbport_indirect_guard.h"
#include "bbport_toggles.h"
#include "video_core/host_shaders/indirect_dispatch_guard_comp.h"
#include "video_core/renderer_vulkan/vk_indirect_guard.h"
#include "video_core/renderer_vulkan/vk_instance.h"

#include <vk_mem_alloc.h>

namespace Vulkan::IndirectGuard {

Checker::Checker(const Instance& instance) {
    const auto properties = instance.GetPhysicalDevice().getProperties();
    const auto& device_max = properties.limits.maxComputeWorkGroupCount;
    const u32 maximum[3] = {device_max[0], device_max[1], device_max[2]};
    const auto rule =
        BbIndirectGuard::MakeLimits(maximum, std::getenv("BB_INDIRECT_GROUP_LIMIT"));
    if (rule.total == 0) {
        std::printf("Indirect dispatch check: off (BB_INDIRECT_GROUP_LIMIT=0)\n");
        return;
    }
    limits[0] = rule.x;
    limits[1] = rule.y;
    limits[2] = rule.z;
    limits[3] = rule.total;
    // A power of two in Vulkan; the counts are dword aligned anyway.
    storage_alignment = std::max<u64>(properties.limits.minStorageBufferOffsetAlignment, 4);
    allocator = instance.GetAllocator();

    // The slots: written by the check, read as the dispatch's counts.
    const VkBufferCreateInfo slot_ci{
        .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        .size = u64{NumSlots} * SlotBytes,
        .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT};
    const VmaAllocationCreateInfo slot_alloc{.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    // The reports: read by this side after the GPU wrote them, so host visible and coherent.
    const VkBufferCreateInfo report_ci{.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
                                       .size = ReportBytes,
                                       .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT};
    const VmaAllocationCreateInfo report_alloc{
        .flags = VMA_ALLOCATION_CREATE_MAPPED_BIT | VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT,
        .usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST,
        .requiredFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT};
    VmaAllocationInfo report_info{};
    if (vmaCreateBuffer(allocator, &slot_ci, &slot_alloc, &slot_buffer, &slot_allocation,
                        nullptr) != VK_SUCCESS ||
        vmaCreateBuffer(allocator, &report_ci, &report_alloc, &report_buffer, &report_allocation,
                        &report_info) != VK_SUCCESS ||
        !report_info.pMappedData ||
        !CreateObjects(objects, instance.GetDevice(), INDIRECT_DISPATCH_GUARD_COMP)) {
        std::printf("Indirect dispatch check: unavailable (its buffers or pipeline could not be "
                    "made)\n");
        return;
    }
    std::memset(report_info.pMappedData, 0, ReportBytes);
    reports = static_cast<volatile u32*>(report_info.pMappedData);
    enabled = true;
    std::printf("Indirect dispatch check: on, at most %u groups (%u x %u x %u per dimension)\n",
                limits[3], limits[0], limits[1], limits[2]);
}

Checker::~Checker() {
    if (slot_buffer) {
        vmaDestroyBuffer(allocator, slot_buffer, slot_allocation);
    }
    if (report_buffer) {
        vmaDestroyBuffer(allocator, report_buffer, report_allocation);
    }
}

Checked Checker::Prepare(vk::Buffer buffer, u64 offset, u64 hash, u64 address,
                         std::array<vk::DescriptorBufferInfo, 3>& buffers, Push& push) {
    const u64 bound = offset & ~(storage_alignment - 1);
    const u32 slot = next_slot;
    next_slot = (next_slot + 1) % NumSlots;
    u32 ticket = ++next_ticket;
    if (ticket == 0) { // 0 means "not written yet" in the report ring
        ticket = ++next_ticket;
    }
    if (ticket == 1) {
        std::printf("Indirect dispatch check: first dispatch checked (shader %08llx)\n",
                    static_cast<unsigned long long>(hash));
    }
    tickets[ticket % tickets.size()] = {ticket, hash, address,
                                        BbStats::gpu_frames.load(std::memory_order_relaxed)};
    buffers[0] = vk::DescriptorBufferInfo{buffer, bound, offset - bound + 3 * sizeof(u32)};
    buffers[1] = vk::DescriptorBufferInfo{slot_buffer, 0, u64{NumSlots} * SlotBytes};
    buffers[2] = vk::DescriptorBufferInfo{report_buffer, 0, ReportBytes};
    push = {.limits = {limits[0], limits[1], limits[2], limits[3]},
            .source = static_cast<u32>((offset - bound) / sizeof(u32)),
            .slot = slot * (SlotBytes / static_cast<u32>(sizeof(u32))),
            .ticket = ticket,
            .capacity = ReportCapacity};
    return {slot_buffer, u64{slot} * SlotBytes};
}

void Checker::Poll() {
    if (!reports) {
        return;
    }
    const u32 count = reports[0];
    if (count == logged) {
        return;
    }
    if (count - logged > ReportCapacity) { // the ring went round: the oldest are gone
        skipped += count - logged - ReportCapacity;
        logged = count - ReportCapacity;
    }
    while (logged != count) {
        volatile u32* entry = reports + 4 + (logged % ReportCapacity) * 4;
        const u32 ticket = entry[0];
        if (ticket == 0) {
            break; // not written yet: the next call reads it
        }
        const u32 x = entry[1], y = entry[2], z = entry[3];
        entry[0] = 0;
        ++logged;
        ++skipped;
        if (!BbIndirectGuard::ShouldReport(skipped)) {
            continue;
        }
        const Ticket& known = tickets[ticket % tickets.size()];
        if (known.ticket == ticket) {
            std::printf("Indirect dispatch check: skipped shader %08llx, %u x %u x %u groups read "
                        "at %#llx (frame %llu; number %llu of this run; limit %u groups)\n",
                        static_cast<unsigned long long>(known.hash), x, y, z,
                        static_cast<unsigned long long>(known.address),
                        static_cast<unsigned long long>(known.frame),
                        static_cast<unsigned long long>(skipped), limits[3]);
        } else {
            std::printf("Indirect dispatch check: skipped a dispatch with %u x %u x %u groups "
                        "(number %llu of this run; limit %u groups)\n",
                        x, y, z, static_cast<unsigned long long>(skipped), limits[3]);
        }
        std::fflush(stdout);
    }
}

} // namespace Vulkan::IndirectGuard
