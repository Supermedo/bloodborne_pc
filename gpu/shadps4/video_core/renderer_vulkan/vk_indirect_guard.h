// SPDX-FileCopyrightText: Copyright 2026 bbport contributors
// SPDX-License-Identifier: GPL-2.0-or-later
// bbport: the check before indirect dispatches (host_shaders/indirect_dispatch_guard.comp). The
// recording is a template so the test (tests/test_indirect_guard.cpp) runs the same commands with
// its own Vulkan device.
#pragma once

#include <array>
#include <span>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_common.h"

struct VmaAllocator_T;
struct VmaAllocation_T;

namespace Vulkan {

class Instance;

namespace IndirectGuard {

/// Slots the checked counts go to, taken in turn: 16 bytes each, x, y, z and one unused.
inline constexpr u32 NumSlots = 1024;
inline constexpr u32 SlotBytes = 16;
/// The report ring the shader writes skipped counts to: a 16-byte header (the count), then
/// 16-byte entries (ticket, x, y, z).
inline constexpr u32 ReportCapacity = 256;
inline constexpr u64 ReportBytes = 16 + u64{ReportCapacity} * 16;

/// The shader's push constants.
struct Push {
    u32 limits[4]; ///< groups per dimension, then groups in all
    u32 source;    ///< dword of the counts in the source binding
    u32 slot;      ///< dword of the slot in the slot buffer
    u32 ticket;    ///< which dispatch this is, never 0
    u32 capacity;  ///< ReportCapacity
};
static_assert(sizeof(Push) == 32);

struct Objects {
    vk::UniqueDescriptorSetLayout set_layout;
    vk::UniquePipelineLayout layout;
    vk::UniquePipeline pipeline;
};

/// The pipeline of the check: three storage buffers (source, slots, reports) as push descriptors.
template <typename Dispatch = VULKAN_HPP_DEFAULT_DISPATCHER_TYPE>
bool CreateObjects(Objects& objects, vk::Device device, std::span<const u32> spirv,
                   const Dispatch& d = VULKAN_HPP_DEFAULT_DISPATCHER) {
    std::array<vk::DescriptorSetLayoutBinding, 3> bindings{};
    for (u32 i = 0; i < 3; ++i) {
        bindings[i] = {.binding = i,
                       .descriptorType = vk::DescriptorType::eStorageBuffer,
                       .descriptorCount = 1,
                       .stageFlags = vk::ShaderStageFlagBits::eCompute};
    }
    auto set_layout = device.createDescriptorSetLayoutUnique(
        {.flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
         .bindingCount = static_cast<u32>(bindings.size()),
         .pBindings = bindings.data()},
        nullptr, d);
    if (set_layout.result != vk::Result::eSuccess) {
        return false;
    }
    const vk::PushConstantRange range{
        .stageFlags = vk::ShaderStageFlagBits::eCompute, .offset = 0, .size = sizeof(Push)};
    auto layout = device.createPipelineLayoutUnique({.setLayoutCount = 1,
                                                     .pSetLayouts = &*set_layout.value,
                                                     .pushConstantRangeCount = 1,
                                                     .pPushConstantRanges = &range},
                                                    nullptr, d);
    if (layout.result != vk::Result::eSuccess) {
        return false;
    }
    auto module = device.createShaderModuleUnique(
        {.codeSize = spirv.size_bytes(), .pCode = spirv.data()}, nullptr, d);
    if (module.result != vk::Result::eSuccess) {
        return false;
    }
    auto pipeline = device.createComputePipelineUnique(
        {}, {.stage = {.stage = vk::ShaderStageFlagBits::eCompute,
                       .module = *module.value,
                       .pName = "main"},
             .layout = *layout.value},
        nullptr, d);
    if (pipeline.result != vk::Result::eSuccess) {
        return false;
    }
    objects.set_layout = std::move(set_layout.value);
    objects.layout = std::move(layout.value);
    objects.pipeline = std::move(pipeline.value);
    return true;
}

/// The check, then the barrier that lets the dispatch read the slot. Record it before the
/// dispatch's own pipeline layout gets its push constants and descriptors: the check's layout
/// would disturb them.
///
/// The barrier's first scope (the compute shader stage and the stages before it) also covers the
/// indirect reads of every dispatch before it, so a slot taken again later is free by then.
template <typename Dispatch = VULKAN_HPP_DEFAULT_DISPATCHER_TYPE>
void Record(vk::CommandBuffer cmdbuf, const Objects& objects,
            const std::array<vk::DescriptorBufferInfo, 3>& buffers, const Push& push,
            const Dispatch& d = VULKAN_HPP_DEFAULT_DISPATCHER) {
    std::array<vk::WriteDescriptorSet, 3> writes{};
    for (u32 i = 0; i < 3; ++i) {
        writes[i] = {.dstBinding = i,
                     .descriptorCount = 1,
                     .descriptorType = vk::DescriptorType::eStorageBuffer,
                     .pBufferInfo = &buffers[i]};
    }
    cmdbuf.bindPipeline(vk::PipelineBindPoint::eCompute, *objects.pipeline, d);
    cmdbuf.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, *objects.layout, 0, writes, d);
    cmdbuf.pushConstants(*objects.layout, vk::ShaderStageFlagBits::eCompute, 0, sizeof(Push),
                         &push, d);
    cmdbuf.dispatch(1, 1, 1, d);
    const vk::MemoryBarrier2 barrier{.srcStageMask = vk::PipelineStageFlagBits2::eComputeShader,
                                     .srcAccessMask = vk::AccessFlagBits2::eShaderWrite,
                                     .dstStageMask = vk::PipelineStageFlagBits2::eDrawIndirect,
                                     .dstAccessMask = vk::AccessFlagBits2::eIndirectCommandRead};
    cmdbuf.pipelineBarrier2({.memoryBarrierCount = 1, .pMemoryBarriers = &barrier}, d);
}

/// Where a checked dispatch reads its counts.
struct Checked {
    vk::Buffer buffer;
    u64 offset;
};

/// The checker of the renderer (one, on the thread that records dispatches).
class Checker {
public:
    /// Off when BB_INDIRECT_GROUP_LIMIT=0 or when its objects cannot be made.
    explicit Checker(const Instance& instance);
    ~Checker();
    Checker(const Checker&) = delete;
    Checker& operator=(const Checker&) = delete;

    bool Enabled() const {
        return enabled;
    }

    /// Takes a slot and a ticket for the dispatch of shader `hash` whose counts are at `offset`
    /// of `buffer` (guest address `address`), and fills what Record needs.
    Checked Prepare(vk::Buffer buffer, u64 offset, u64 hash, u64 address,
                    std::array<vk::DescriptorBufferInfo, 3>& buffers, Push& push);

    const Objects& GetObjects() const {
        return objects;
    }

    /// Logs the dispatches the GPU skipped since the last call.
    void Poll();

private:
    struct Ticket {
        u32 ticket;
        u64 hash;
        u64 address;
        u64 frame;
    };

    bool enabled = false;
    Objects objects;
    u32 limits[4]{};
    u64 storage_alignment = 16;
    VmaAllocator_T* allocator{};
    VkBuffer slot_buffer{};
    VmaAllocation_T* slot_allocation{};
    VkBuffer report_buffer{};
    VmaAllocation_T* report_allocation{};
    volatile u32* reports = nullptr; ///< host visible and coherent
    u32 next_slot = 0;
    u32 next_ticket = 0;
    u32 logged = 0;                  ///< report entries read so far
    u64 skipped = 0;                 ///< dispatches skipped in this run
    std::array<Ticket, 4096> tickets{};
};

} // namespace IndirectGuard
} // namespace Vulkan
