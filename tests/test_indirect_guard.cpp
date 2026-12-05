// SPDX-License-Identifier: GPL-2.0-or-later
// The check before indirect dispatches (vk_indirect_guard.h) on a real device: its shader and its
// recording, then the indirect dispatch that reads the checked counts, all in one submission with
// two slots taken in turn. Counts within the limits run as they are; nonsense counts run no groups
// and land in the report ring with their ticket. Standalone Vulkan context: no game is needed.
#include "bbport_indirect_guard.h"
#include "common/types.h"
#include "video_core/host_shaders/indirect_dispatch_guard_comp.h"
#include "video_core/host_shaders/test_indirect_groups_comp.h"
#include "video_core/renderer_vulkan/vk_indirect_guard.h"
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

using namespace Vulkan;

static void TestLimits() {
    const u32 device_max[3] = {2147483647u, 65535u, 65535u};
    const auto plain = BbIndirectGuard::MakeLimits(device_max, nullptr);
    assert(plain.x == 2147483647u && plain.y == 65535u && plain.z == 65535u);
    assert(plain.total == BbIndirectGuard::DefaultTotal);
    assert(BbIndirectGuard::MakeLimits(device_max, "").total == BbIndirectGuard::DefaultTotal);
    assert(BbIndirectGuard::MakeLimits(device_max, "words").total == BbIndirectGuard::DefaultTotal);
    assert(BbIndirectGuard::MakeLimits(device_max, "0").total == 0);
    assert(BbIndirectGuard::MakeLimits(device_max, "5000").total == 5000);
    assert(BbIndirectGuard::MakeLimits(device_max, "99999999999").total == 0xFFFFFFFFu);

    // The counts seen in the hangs, and the game's own sizes.
    assert(!BbIndirectGuard::Fits(1200000000u, 1, 1, plain));
    assert(!BbIndirectGuard::Fits(3800000000u, 1, 1, plain));
    assert(!BbIndirectGuard::Fits(65535, 65535, 65535, plain)); // the product, not each one
    assert(!BbIndirectGuard::Fits(1, 70000, 1, plain));          // y past the device's maximum
    assert(BbIndirectGuard::Fits(4096, 1, 1, plain));
    assert(BbIndirectGuard::Fits(1024, 1024, 1, plain));          // the total exactly
    assert(!BbIndirectGuard::Fits(1024, 1024, 2, plain));
    assert(BbIndirectGuard::Fits(0, 70000, 0, {65535, 65535, 65535, 10}) == false);
    assert(BbIndirectGuard::Fits(0, 5, 5, plain)); // no groups: nothing to skip

    u32 logged = 0;
    for (u64 count = 1; count <= 100000; ++count) {
        logged += BbIndirectGuard::ShouldReport(count) ? 1 : 0;
    }
    assert(logged == 8 + 13); // 1-8, then 16, 32, ..., 65536
}

int main() {
    TestLimits();

    static vk::detail::DynamicLoader loader;
    vk::detail::DispatchLoaderDynamic d;
    d.init(loader.getProcAddress<PFN_vkGetInstanceProcAddr>("vkGetInstanceProcAddr"));
    const vk::ApplicationInfo application{.pApplicationName = "Indirect dispatch check test",
                                          .apiVersion = VK_API_VERSION_1_3};
    auto instance = vk::createInstanceUnique({.pApplicationInfo = &application}, nullptr, d).value;
    d.init(*instance);
    const auto physical = instance->enumeratePhysicalDevices(d).value.at(0);
    const auto families = physical.getQueueFamilyProperties(d);
    u32 family = 0;
    while (family < families.size() &&
           !(families[family].queueFlags & vk::QueueFlagBits::eCompute)) {
        ++family;
    }
    assert(family < families.size());
    const float priority = 1.f;
    const vk::DeviceQueueCreateInfo queue_ci{
        .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority};
    vk::PhysicalDeviceVulkan13Features features13{.synchronization2 = true};
    const char* extension = VK_KHR_PUSH_DESCRIPTOR_EXTENSION_NAME;
    auto owned_device = physical
                            .createDeviceUnique({.pNext = &features13,
                                                 .queueCreateInfoCount = 1,
                                                 .pQueueCreateInfos = &queue_ci,
                                                 .enabledExtensionCount = 1,
                                                 .ppEnabledExtensionNames = &extension},
                                                nullptr, d)
                            .value;
    const auto device = *owned_device;
    d.init(device);
    const auto queue = device.getQueue(family, 0, d);
    const auto properties = physical.getProperties(d);
    std::printf("Indirect dispatch check test GPU: %s\n", properties.deviceName.data());

    auto pool = device.createCommandPoolUnique({.queueFamilyIndex = family}, nullptr, d).value;
    auto commands = device
                        .allocateCommandBuffersUnique({.commandPool = *pool,
                                                       .level = vk::CommandBufferLevel::ePrimary,
                                                       .commandBufferCount = 1},
                                                      d)
                        .value;
    const auto cmd = *commands[0];
    auto fence = device.createFenceUnique({}, nullptr, d).value;
    const auto memory_properties = physical.getMemoryProperties(d);

    // Host visible, coherent buffers, so the test reads and writes them directly.
    struct HostBuffer {
        vk::UniqueBuffer buffer;
        vk::UniqueDeviceMemory memory;
        u32* data;
    };
    const auto make_buffer = [&](vk::DeviceSize size, vk::BufferUsageFlags usage) {
        HostBuffer b;
        b.buffer = device.createBufferUnique({.size = size, .usage = usage}, nullptr, d).value;
        const auto requirements = device.getBufferMemoryRequirements(*b.buffer, d);
        const auto wanted =
            vk::MemoryPropertyFlagBits::eHostVisible | vk::MemoryPropertyFlagBits::eHostCoherent;
        u32 type = 0;
        while (!((requirements.memoryTypeBits >> type) & 1) ||
               (memory_properties.memoryTypes[type].propertyFlags & wanted) != wanted) {
            ++type;
            assert(type < memory_properties.memoryTypeCount);
        }
        b.memory = device
                       .allocateMemoryUnique(
                           {.allocationSize = requirements.size, .memoryTypeIndex = type}, nullptr,
                           d)
                       .value;
        assert(device.bindBufferMemory(*b.buffer, *b.memory, 0, d) == vk::Result::eSuccess);
        b.data = static_cast<u32*>(device.mapMemory(*b.memory, 0, size, {}, d).value);
        std::memset(b.data, 0, size);
        return b;
    };

    struct Case {
        u32 x, y, z;
    };
    // Groups in all at most 1000 here, so the counting dispatches stay small.
    const IndirectGuard::Push base_push{.limits = {65535, 65535, 65535, 1000}};
    const BbIndirectGuard::Limits limits{65535, 65535, 65535, 1000};
    const std::vector<Case> cases = {
        {7, 1, 1},          {10, 10, 10},   {10, 10, 11}, {1200000000u, 1, 1},
        {3800000000u, 1, 1}, {0, 5, 5},     {70000, 1, 1}, {65535, 65535, 65535},
        {1, 1, 1000},       {3, 4, 5},      {1, 0, 1},     {999, 2, 1},
    };
    const u32 count = static_cast<u32>(cases.size());
    const u64 alignment = std::max<u64>(properties.limits.minStorageBufferOffsetAlignment, 4);
    const u64 counter_stride = std::max<u64>(alignment, 16);

    // Each case's counts at an offset that is not aligned, as the game's are.
    auto source = make_buffer(4096, vk::BufferUsageFlagBits::eStorageBuffer);
    auto slots = make_buffer(u64{IndirectGuard::NumSlots} * IndirectGuard::SlotBytes,
                             vk::BufferUsageFlagBits::eStorageBuffer |
                                 vk::BufferUsageFlagBits::eIndirectBuffer);
    auto reports = make_buffer(IndirectGuard::ReportBytes, vk::BufferUsageFlagBits::eStorageBuffer);
    auto counters = make_buffer(counter_stride * count, vk::BufferUsageFlagBits::eStorageBuffer);

    IndirectGuard::Objects check;
    assert(IndirectGuard::CreateObjects(check, device, INDIRECT_DISPATCH_GUARD_COMP, d));

    // The counting pipeline.
    const vk::DescriptorSetLayoutBinding counter_binding{
        .binding = 0,
        .descriptorType = vk::DescriptorType::eStorageBuffer,
        .descriptorCount = 1,
        .stageFlags = vk::ShaderStageFlagBits::eCompute};
    auto counter_set = device
                           .createDescriptorSetLayoutUnique(
                               {.flags = vk::DescriptorSetLayoutCreateFlagBits::ePushDescriptorKHR,
                                .bindingCount = 1,
                                .pBindings = &counter_binding},
                               nullptr, d)
                           .value;
    auto counter_layout =
        device.createPipelineLayoutUnique({.setLayoutCount = 1, .pSetLayouts = &*counter_set},
                                          nullptr, d)
            .value;
    auto counter_module = device
                              .createShaderModuleUnique({.codeSize = sizeof(TEST_INDIRECT_GROUPS_COMP),
                                                         .pCode = TEST_INDIRECT_GROUPS_COMP},
                                                        nullptr, d)
                              .value;
    auto counter_pipeline = device
                                .createComputePipelineUnique(
                                    {}, {.stage = {.stage = vk::ShaderStageFlagBits::eCompute,
                                                   .module = *counter_module,
                                                   .pName = "main"},
                                         .layout = *counter_layout},
                                    nullptr, d)
                                .value;

    assert(cmd.begin({.flags = vk::CommandBufferUsageFlagBits::eOneTimeSubmit}, d) ==
           vk::Result::eSuccess);
    for (u32 i = 0; i < count; ++i) {
        const u64 offset = 4 + u64{i} * 20;
        source.data[offset / 4 + 0] = cases[i].x;
        source.data[offset / 4 + 1] = cases[i].y;
        source.data[offset / 4 + 2] = cases[i].z;
        const u64 bound = offset & ~(alignment - 1);
        const u32 slot = i % 2; // two slots in turn: each is taken again right after
        const std::array<vk::DescriptorBufferInfo, 3> buffers{{
            {*source.buffer, bound, offset - bound + 12},
            {*slots.buffer, 0, u64{IndirectGuard::NumSlots} * IndirectGuard::SlotBytes},
            {*reports.buffer, 0, IndirectGuard::ReportBytes},
        }};
        IndirectGuard::Push push = base_push;
        push.source = static_cast<u32>((offset - bound) / 4);
        push.slot = slot * (IndirectGuard::SlotBytes / 4);
        push.ticket = i + 1;
        push.capacity = IndirectGuard::ReportCapacity;
        IndirectGuard::Record(cmd, check, buffers, push, d);

        const vk::DescriptorBufferInfo counter_info{*counters.buffer, counter_stride * i, 4};
        const vk::WriteDescriptorSet counter_write{.dstBinding = 0,
                                                   .descriptorCount = 1,
                                                   .descriptorType =
                                                       vk::DescriptorType::eStorageBuffer,
                                                   .pBufferInfo = &counter_info};
        cmd.bindPipeline(vk::PipelineBindPoint::eCompute, *counter_pipeline, d);
        cmd.pushDescriptorSetKHR(vk::PipelineBindPoint::eCompute, *counter_layout, 0,
                                 counter_write, d);
        cmd.dispatchIndirect(*slots.buffer, u64{slot} * IndirectGuard::SlotBytes, d);
    }
    const vk::MemoryBarrier2 to_host{.srcStageMask = vk::PipelineStageFlagBits2::eComputeShader,
                                     .srcAccessMask = vk::AccessFlagBits2::eShaderWrite,
                                     .dstStageMask = vk::PipelineStageFlagBits2::eHost,
                                     .dstAccessMask = vk::AccessFlagBits2::eHostRead};
    cmd.pipelineBarrier2({.memoryBarrierCount = 1, .pMemoryBarriers = &to_host}, d);
    assert(cmd.end(d) == vk::Result::eSuccess);
    const vk::SubmitInfo submit{.commandBufferCount = 1, .pCommandBuffers = &cmd};
    assert(queue.submit(submit, *fence, d) == vk::Result::eSuccess);
    assert(device.waitForFences(*fence, true, UINT64_MAX, d) == vk::Result::eSuccess);

    u32 skipped = 0;
    std::vector<bool> reported(count + 1, false);
    for (u32 i = 0; i < count; ++i) {
        const auto& c = cases[i];
        const bool fits = BbIndirectGuard::Fits(c.x, c.y, c.z, limits);
        const u64 expected = fits ? u64{c.x} * c.y * c.z : 0;
        const u32 ran = counters.data[counter_stride * i / 4];
        std::printf("  %u x %u x %u: %s, %u groups ran\n", c.x, c.y, c.z,
                    fits ? "runs" : "skipped", ran);
        assert(ran == expected);
        skipped += fits ? 0 : 1;
    }
    const volatile u32* ring = reports.data;
    assert(ring[0] == skipped);
    for (u32 e = 0; e < skipped; ++e) {
        const u32 ticket = ring[4 + e * 4];
        assert(ticket >= 1 && ticket <= count && !reported[ticket]);
        reported[ticket] = true;
        const auto& c = cases[ticket - 1];
        assert(!BbIndirectGuard::Fits(c.x, c.y, c.z, limits));
        assert(ring[5 + e * 4] == c.x && ring[6 + e * 4] == c.y && ring[7 + e * 4] == c.z);
    }
    std::printf("Indirect dispatch check test: %u cases, %u skipped and reported: OK\n", count,
                skipped);
    return 0;
}
