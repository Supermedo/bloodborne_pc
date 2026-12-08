// SPDX-FileCopyrightText: Copyright 2025-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>

#include "common/hash.h"
#include "common/serdes.h"
#include "core/emulator_settings.h"
#include "shader_recompiler/frontend/fetch_shader.h"
#include "shader_recompiler/info.h"
#include "video_core/cache_storage.h"
#include "video_core/renderer_vulkan/vk_instance.h"
#include "video_core/renderer_vulkan/vk_pipeline_cache.h"
#include "video_core/renderer_vulkan/vk_shader_util.h"
#include "video_core/shader_build.h"

namespace Serialization {
/* You should increment versions below once corresponding serialization scheme is changed. */
// bbport: above every version a release has used (1.9.2: 11, 8, 6), never back to an old one: the
// GPU rollback to 1.8.2's code took them back to 7, 7, 5, and a cache another build wrote into
// the same folder then passed as this build's.
// Projection jitter needs recompiled vertex shaders, including for existing caches.
// 1.9.8.5 beta 2 used 15, 9, 8. Now: GCN float rules and the float render-target guard in the
// shaders, vertex shaders paired only with the same binding base (StageSpecialization).
static constexpr u32 ShaderBinaryVersion = 16u;
static constexpr u32 ShaderMetaVersion = 10u;
static constexpr u32 PipelineKeyVersion = 9u;

// bbport: shader binaries carry no version of their own, so their names do: a build with another
// version writes its binaries beside these instead of over them (where a shader's metadata
// passed its version check and then loaded the other build's binary).
static std::string ShaderBinaryName(u64 pgm_hash, size_t perm_idx) {
    return fmt::format("{:#018x}_{}_v{}", pgm_hash, perm_idx, ShaderBinaryVersion);
}
} // namespace Serialization

namespace Vulkan {

void RegisterPipelineData(const ComputePipelineKey& key,
                          ComputePipeline::SerializationSupport& sdata) {
    if (!Storage::DataBase::Instance().IsOpened()) {
        return;
    }

    Serialization::Archive ar{};
    Serialization::Writer pldata{ar};

    pldata.Write(Serialization::PipelineKeyVersion);
    pldata.Write(u32{1}); // compute

    key.Serialize(ar);
    sdata.Serialize(ar);

    Storage::DataBase::Instance().Save(Storage::BlobType::PipelineKey,
                                       fmt::format("c_{:#018x}", key.value), ar.TakeOff());
}

void RegisterPipelineData(const GraphicsPipelineKey& key, u64 hash,
                          GraphicsPipeline::SerializationSupport& sdata) {
    if (!Storage::DataBase::Instance().IsOpened()) {
        return;
    }

    Serialization::Archive ar{};
    Serialization::Writer pldata{ar};

    pldata.Write(Serialization::PipelineKeyVersion);
    pldata.Write(u32{0}); // graphics

    key.Serialize(ar);
    sdata.Serialize(ar);

    Storage::DataBase::Instance().Save(Storage::BlobType::PipelineKey,
                                       fmt::format("g_{:#018x}", hash), ar.TakeOff());
}

void RegisterShaderMeta(const Shader::Info& info,
                        const std::optional<Shader::Gcn::FetchShaderData>& fetch_shader_data,
                        const Shader::StageSpecialization& spec, size_t perm_hash,
                        size_t perm_idx) {
    if (!Storage::DataBase::Instance().IsOpened()) {
        return;
    }

    Serialization::Archive ar;
    Serialization::Writer meta{ar};

    meta.Write(Serialization::ShaderMetaVersion);
    meta.Write(Serialization::ShaderBinaryVersion);

    meta.Write(perm_hash);
    meta.Write(perm_idx);

    spec.Serialize(ar);
    info.Serialize(ar);

    Storage::DataBase::Instance().Save(Storage::BlobType::ShaderMeta,
                                       fmt::format("{:#018x}", perm_hash), ar.TakeOff());
}

void RegisterShaderBinary(std::vector<u32>&& spv, u64 pgm_hash, size_t perm_idx) {
    if (!Storage::DataBase::Instance().IsOpened()) {
        return;
    }

    Storage::DataBase::Instance().Save(Storage::BlobType::ShaderBinary,
                                       Serialization::ShaderBinaryName(pgm_hash, perm_idx),
                                       std::move(spv));
}

bool LoadShaderMeta(Serialization::Archive& ar, Shader::Info& info,
                    std::optional<Shader::Gcn::FetchShaderData>& fetch_shader_data,
                    Shader::StageSpecialization& spec, size_t& perm_idx) {
    Serialization::Reader meta{ar};

    u32 meta_version{};
    meta.Read(meta_version);
    if (meta_version != Serialization::ShaderMetaVersion) {
        return false;
    }

    u32 binary_version{};
    meta.Read(binary_version);
    if (binary_version != Serialization::ShaderBinaryVersion) {
        return false;
    }

    u64 perm_hash_ar{};
    meta.Read(perm_hash_ar);
    meta.Read(perm_idx);

    spec.Deserialize(ar);
    info.Deserialize(ar);

    // bbport: motion vertex shaders used to embed the session's buffer addresses and were
    // never loaded. They now read them from specialization constants given when the pipeline
    // is made, so they load like any other; only after the motion buffers exist (WarmUpMotion),
    // and only into a pipeline whose key asks for motion (LoadGraphicsPipeline).
    if (info.hw_stage == Shader::HwStage::Vertex && spec.runtime_info.hw.vs.motion_vectors &&
        Shader::MotionVectors::positions_address == 0) {
        return false;
    }

    // bbport: only a stage with a fetch shader sets it, as the run-time path does
    // (PipelineCache::RefreshGraphicsStages). The geometry stage loads after the vertex stage and
    // has none, so it cleared the vertex stage's: preloaded geometry pipelines read no vertices.
    if (spec.fetch_shader_data) {
        fetch_shader_data = spec.fetch_shader_data;
    }
    return true;
}

void ComputePipelineKey::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer key{ar};
    key.Write(value);
}

bool ComputePipelineKey::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader key{ar};
    key.Read(value);
    return true;
}

void ComputePipeline::SerializationSupport::Serialize(Serialization::Archive& ar) const {
    // Nothing here yet
    return;
}

bool ComputePipeline::SerializationSupport::Deserialize(Serialization::Archive& ar) {
    // Nothing here yet
    return true;
}

struct PipelineCache::PreloadJob {
    bool compute{};
    ComputePipelineKey compute_key{};
    GraphicsPipelineKey graphics_key{};
    std::array<const Shader::Info*, MaxShaderStages> infos{};
    std::array<Shader::RuntimeInfo, MaxShaderStages> runtime_infos{};
    std::array<vk::ShaderModule, MaxShaderStages> modules{};
    std::optional<Shader::Gcn::FetchShaderData> fetch_shader{};
    GraphicsPipeline::SerializationSupport graphics_sdata{};
    ComputePipeline::SerializationSupport compute_sdata{};
    std::unique_ptr<GraphicsPipeline> graphics;
    std::unique_ptr<ComputePipeline> compute_pipeline;
};

bool PipelineCache::LoadComputePipeline(Serialization::Archive& ar) {
    compute_key.Deserialize(ar);

    ComputePipeline::SerializationSupport sdata{};
    sdata.Deserialize(ar);

    std::vector<u8> meta_blob;
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderMeta,
                                       fmt::format("{:#018x}", compute_key.value), meta_blob);
    if (meta_blob.empty()) {
        return false;
    }

    Serialization::Archive meta_ar{std::move(meta_blob)};

    if (!LoadPipelineStage(meta_ar, 0)) {
        return false;
    }

    const auto [it, is_new] = compute_pipelines.try_emplace(compute_key);
    ASSERT(is_new);

    if (preload_jobs) {
        auto& job = preload_jobs->emplace_back();
        job.compute = true;
        job.compute_key = compute_key;
        job.infos = sel.infos;
        job.modules = sel.modules;
        sel.infos.fill(nullptr);
        sel.modules.fill(nullptr);
        return true;
    }

    it.value() =
        std::make_unique<ComputePipeline>(instance, scheduler, desc_heap, profile, *pipeline_cache,
                                          compute_key, *sel.infos[0], sel.modules[0], sdata, true);

    sel.infos.fill(nullptr);
    sel.modules.fill(nullptr);

    // bbport: a cached pipeline the driver cannot create (a new driver, or one saved by a build
    // that stopped on it) stopped every start here. It is compiled again when the game uses it.
    if (!it.value()->IsValid()) {
        compute_pipelines.erase(compute_key);
        return false;
    }
    return true;
}

void GraphicsPipelineKey::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer key{ar};

    key.Write(this, sizeof(*this));
}

bool GraphicsPipelineKey::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader key{ar};

    key.Read(this, sizeof(*this));
    return true;
}

void GraphicsPipeline::SerializationSupport::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer sdata{ar};

    sdata.Write(&vertex_attributes, sizeof(vertex_attributes));
    sdata.Write(&vertex_bindings, sizeof(vertex_bindings));
    sdata.Write(&divisors, sizeof(divisors));
    sdata.Write(multisampling);
    sdata.Write(tcs);
    sdata.Write(tes);
}

bool GraphicsPipeline::SerializationSupport::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader sdata{ar};

    sdata.Read(&vertex_attributes, sizeof(vertex_attributes));
    sdata.Read(&vertex_bindings, sizeof(vertex_bindings));
    sdata.Read(&divisors, sizeof(divisors));
    sdata.Read(multisampling);
    sdata.Read(tcs);
    sdata.Read(tes);
    return true;
}

bool PipelineCache::LoadGraphicsPipeline(Serialization::Archive& ar) {
    // bbport: a pipeline that failed to load (a stale stage) returned with the stages it had
    // already loaded still selected, and the next one kept them for the stages it does not have:
    // a shadow pipeline (no fragment shader) was built with another pipeline's fragment shader,
    // and cast striped shadows (Chalice Dungeons, NVIDIA, a cache with stale entries).
    sel.infos.fill(nullptr);
    sel.modules.fill(nullptr);
    sel.fetch_shader.reset();
    sel.graphics_key.Deserialize(ar);

    // bbport: motion-vector pipelines are never preloaded. Their vertex shader embeds session-
    // local buffer addresses (see LoadShaderMeta), and the shader metadata is stored once per
    // program, not per permutation: the meta found for a motion pipeline's stages could be the
    // plain permutation, so LoadShaderMeta's motion check missed it and the preload built the
    // 8-attachment motion key with plain shaders. The AMD driver refused some of these
    // (ErrorUnknown: the startup crash), and the ones it accepted were registered under the
    // motion key without motion output. Built at first use instead, like the vertex shaders.
    // Now (spec constants, see LoadShaderMeta) they are preloaded in a second pass once the
    // motion buffers exist (WarmUpMotion), and every stage must agree with the key (below).
    if (sel.graphics_key.motion_vectors && !motion_pass) {
        return false;
    }

    GraphicsPipeline::SerializationSupport sdata{};
    sdata.Deserialize(ar);

    for (int stage_idx = 0; stage_idx < MaxShaderStages; ++stage_idx) {
        const auto& hash = sel.graphics_key.stage_hashes[stage_idx];
        if (!hash) {
            continue;
        }

        std::vector<u8> meta_blob;
        Storage::DataBase::Instance().Load(Storage::BlobType::ShaderMeta,
                                           fmt::format("{:#018x}", hash), meta_blob);
        if (meta_blob.empty()) {
            return false;
        }

        Serialization::Archive meta_ar{std::move(meta_blob)};

        if (!LoadPipelineStage(meta_ar, stage_idx)) {
            return false;
        }
        // bbport: a motion key only with motion shaders, a plain key only with plain ones (a
        // cached permutation index can name another permutation than the one the key had).
        const auto& rt = sel.runtime_infos[stage_idx];
        const bool want = sel.graphics_key.motion_vectors != 0;
        if ((rt.hw_stage == Shader::HwStage::Vertex && rt.hw.vs.motion_vectors != want) ||
            (rt.hw_stage == Shader::HwStage::Fragment && rt.hw.fs.motion_vectors != want)) {
            return false;
        }
    }

    const auto [it, is_new] = graphics_pipelines.try_emplace(sel.graphics_key);
    ASSERT(is_new);

    if (preload_jobs) {
        auto& job = preload_jobs->emplace_back();
        job.graphics_key = sel.graphics_key;
        job.infos = sel.infos;
        job.runtime_infos = sel.runtime_infos;
        job.modules = sel.modules;
        job.fetch_shader = sel.fetch_shader;
        job.graphics_sdata = sdata;
        sel.infos.fill(nullptr);
        sel.modules.fill(nullptr);
        sel.fetch_shader.reset();
        return true;
    }

    it.value() = std::make_unique<GraphicsPipeline>(
        instance, scheduler, desc_heap, profile, sel.graphics_key, *pipeline_cache, sel.infos,
        sel.runtime_infos, sel.fetch_shader, sel.modules, sdata, true);

    sel.infos.fill(nullptr);
    sel.modules.fill(nullptr);
    sel.fetch_shader.reset();

    // bbport: as for compute pipelines, a failed one is left to compile when the game uses it.
    if (!it.value()->IsValid()) {
        graphics_pipelines.erase(sel.graphics_key);
        return false;
    }
    return true;
}

bool PipelineCache::LoadPipelineStage(Serialization::Archive& ar, size_t stage) {
    auto program = std::make_unique<Program>();
    Shader::StageSpecialization spec{};
    spec.info = &program->info;
    size_t perm_idx{};
    if (!LoadShaderMeta(ar, program->info, sel.fetch_shader, spec, perm_idx)) {
        return false;
    }

    std::vector<u32> spv{};
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderBinary,
                                       Serialization::ShaderBinaryName(program->info.pgm_hash, perm_idx),
                                       spv);
    if (spv.empty()) {
        return false;
    }

    // Permutation hash depends on shader variation index. To prevent collisions, we need insert it
    // at the exact position rather than append

    vk::ShaderModule module{};

    auto [it_pgm, new_program] = program_cache.try_emplace(program->info.pgm_hash);
    if (new_program) {
        module = CompileSPV(spv, instance.GetDevice());
        it_pgm.value() = std::move(program);
    } else {
        const auto& it = std::ranges::find(it_pgm.value()->modules, spec, &Program::Module::spec);
        if (it != it_pgm.value()->modules.end()) {
            // A matching permutation is valid only at its original index. A different index means
            // the store holds entries from more than one cache generation, so this pipeline is
            // left to compile at runtime.
            const auto idx = std::distance(it_pgm.value()->modules.begin(), it);
            if (perm_idx != idx) {
                LOG_WARNING(Render_Vulkan,
                            "Cached permutation {} of {}_{:x} conflicts with index {}, skipping "
                            "preload",
                            perm_idx, program->info.hw_stage, program->info.pgm_hash, idx);
                return false;
            }
            module = it->module;
        } else {
            module = CompileSPV(spv, instance.GetDevice());
        }
    }
    it_pgm.value()->InsertPermut(module, std::move(spec), perm_idx);
    // bbport: the stage's runtime info, as the draw that compiled it had it. The preload left
    // it empty, and the discard shader of a pipeline without a pixel shader is made from the
    // vertex stage's output map (GraphicsPipeline).
    sel.runtime_infos[stage] = it_pgm.value()->modules[perm_idx].spec.runtime_info;

    sel.infos[stage] = &it_pgm.value()->info;
    sel.modules[stage] = module;

    return true;
}

void PipelineCache::WarmUp() {
    if (!EmulatorSettings.IsPipelineCacheEnabled()) {
        return;
    }

    Storage::DataBase::Instance().Open();

    // bbport: the cache holds what one build's recompiler made, and the versions above were not
    // raised with every change to it. Testers whose beta shared a cache folder with another
    // build got that build's shaders: dark pictures and hundreds of "stale pipelines" in their
    // logs, gone once the cache was cleared. The shader build, a fingerprint of the sources that
    // decide the cache (gpu/CMakeLists.txt), marks the build that wrote it; another build's
    // cache is rebuilt, never loaded.
    const std::string_view build{BB_SHADER_BUILD};
    const auto start_cache = [&] {
        Storage::DataBase::Instance().FinishPreload();
        std::vector<u8> profile_data(sizeof(profile));
        std::memcpy(profile_data.data(), &profile, sizeof(profile));
        Storage::DataBase::Instance().Save(Storage::BlobType::ShaderProfile, "profile",
                                           std::move(profile_data));
        Storage::DataBase::Instance().Save(Storage::BlobType::ShaderProfile, "build",
                                           std::vector<u8>(build.begin(), build.end()));
    };

    // Check if cache is compatible
    std::vector<u8> profile_data{};
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderProfile, "profile", profile_data);
    if (profile_data.empty()) {
        std::printf("Pipeline cache: new, for shader build %s\n", BB_SHADER_BUILD);
        start_cache();
        return;
    }
    if (profile_data.size() != sizeof(Shader::Profile)) {
        LOG_WARNING(Render, "Pipeline cache profile has unexpected size ({} != {})",
                    profile_data.size(), sizeof(Shader::Profile));
    }
    Shader::Profile cached_profile{};
    if (profile_data.size() == sizeof(Shader::Profile)) {
        std::memcpy(&cached_profile, profile_data.data(), sizeof(cached_profile));
    }
    if (profile_data.size() != sizeof(Shader::Profile) || cached_profile != profile) {
        // bbport: upstream closed the cache for the session here, so it was never rewritten
        // and every later session compiled every shader again (stutters on each new area).
        // Start a fresh cache for this build and GPU instead.
        LOG_WARNING(Render, "Pipeline cache isn't compatible with current system: rebuilding it");
        Storage::DataBase::Instance().Clear();
        start_cache();
        return;
    }
    std::vector<u8> build_data{};
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderProfile, "build", build_data);
    const std::string cached_build(build_data.begin(), build_data.end());
    if (cached_build != build) {
        LOG_WARNING(Render,
                    "Pipeline cache was written by another build ({}): rebuilding it for this one "
                    "(shader build {})",
                    cached_build.empty() ? "one without a shader build" : cached_build.substr(0, 32),
                    build);
        Storage::DataBase::Instance().Clear();
        start_cache();
        return;
    }

    u32 num_pipelines{};
    u32 num_total_pipelines{};

    // bbport: the stages are read here, one after the other; the pipelines are then built on
    // all CPU cores (BuildPreloaded), where the driver spends nearly all of the preload's time.
    const auto preload_start = std::chrono::steady_clock::now();
    std::vector<PreloadJob> jobs;
    preload_jobs = &jobs;
    Storage::DataBase::Instance().ForEachBlob(
        Storage::BlobType::PipelineKey, [&](std::vector<u8>&& data) {
            ++num_total_pipelines;
            std::vector<u8> blob = data; // kept if the key is left for WarmUpMotion

            Serialization::Archive ar{std::move(data)};
            Serialization::Reader pldata{ar};

            // bbport: a damaged key or shader record (Serialization::CorruptData) is skipped
            // like a stale one; the pipeline is compiled again when the game uses it (from
            // Jgamrot/yharnam-pc a19f1545).
            try {
                u32 version{};
                pldata.Read(version);
                if (version != Serialization::PipelineKeyVersion) {
                    return;
                }

                u32 is_compute{};
                pldata.Read(is_compute);

                bool result{};
                if (is_compute) {
                    result = LoadComputePipeline(ar);
                } else {
                    result = LoadGraphicsPipeline(ar);
                }

                if (result) {
                    ++num_pipelines;
                } else if (!is_compute && sel.graphics_key.motion_vectors) {
                    // Left at the key (LoadGraphicsPipeline): read again in WarmUpMotion.
                    deferred_motion.push_back(std::move(blob));
                }
            } catch (const std::exception&) {
                sel.infos.fill(nullptr);
                sel.modules.fill(nullptr);
                sel.fetch_shader.reset();
            }
        });

    preload_jobs = nullptr;
    num_pipelines -= BuildPreloaded(jobs);
    driver_cache_changes += num_pipelines;
    std::printf("Pipeline cache: preload took %.1f s\n",
                std::chrono::duration<double>(std::chrono::steady_clock::now() - preload_start)
                    .count());

    LOG_INFO(Render, "Preloaded {} pipelines", num_pipelines);
    std::printf("Pipeline cache: %u of %u pipelines preloaded (shader build %s)%s\n",
                num_pipelines, num_total_pipelines, BB_SHADER_BUILD,
                deferred_motion.empty() ? "" : fmt::format("; {} motion pipelines follow",
                                                           deferred_motion.size()).c_str());
    if (num_total_pipelines > num_pipelines + deferred_motion.size()) {
        LOG_WARNING(Render, "{} stale pipelines were found. Consider re-generating the cache",
                    num_total_pipelines - num_pipelines - deferred_motion.size());
    }

    // The motion keys are read in WarmUpMotion, from this preload state.
    preload_open = true;
}

void PipelineCache::WarmUpMotion() {
    if (!Storage::DataBase::Instance().IsOpened()) {
        return;
    }
    auto deferred = std::move(deferred_motion);
    deferred_motion = {};
    // The BDA and SSBO variants differ in their SPIR-V and pipeline layout: preloaded only into
    // a session that uses the path the cache's motion shaders were made for (saved below).
    const std::string path = Shader::MotionVectors::positions_address == 0 ? ""
                             : Shader::MotionVectors::storage_buffers   ? "ssbo"
                                                                        : "bda";
    std::vector<u8> cached_path_data;
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderProfile, "motion",
                                       cached_path_data);
    const std::string cached_path(cached_path_data.begin(), cached_path_data.end());

    const bool motion_ok = !path.empty() && path == cached_path;
    if (preload_open && !deferred.empty() && motion_ok) {
        const auto start = std::chrono::steady_clock::now();
        std::vector<PreloadJob> jobs;
        preload_jobs = &jobs;
        motion_pass = true;
        u32 loaded = 0;
        for (auto& data : deferred) {
            Serialization::Archive ar{std::move(data)};
            Serialization::Reader pldata{ar};
            try {
                u32 version{};
                pldata.Read(version);
                u32 is_compute{};
                pldata.Read(is_compute);
                if (LoadGraphicsPipeline(ar)) {
                    ++loaded;
                }
            } catch (const std::exception&) {
                sel.infos.fill(nullptr);
                sel.modules.fill(nullptr);
                sel.fetch_shader.reset();
            }
        }
        motion_pass = false;
        preload_jobs = nullptr;
        loaded -= BuildPreloaded(jobs);
        driver_cache_changes += loaded;
        std::printf("Pipeline cache: %u of %zu motion pipelines preloaded in %.1f s\n", loaded,
                    deferred.size(),
                    std::chrono::duration<double>(std::chrono::steady_clock::now() - start)
                        .count());
    } else if (!deferred.empty()) {
        std::printf("Pipeline cache: %zu motion pipelines left out (%s)\n", deferred.size(),
                    path.empty() ? "object motion is off" : "made for another motion path");
    }
    if (preload_open) {
        const auto start = std::chrono::steady_clock::now();
        if (const u32 filled = FillPermutations(motion_ok)) {
            std::printf("Pipeline cache: %u more shader permutations loaded in %.2f s\n", filled,
                        std::chrono::duration<double>(std::chrono::steady_clock::now() - start)
                            .count());
        }
        preload_open = false;
        Storage::DataBase::Instance().FinishPreload();
    }
    if (!path.empty() && path != cached_path) {
        Storage::DataBase::Instance().Save(Storage::BlobType::ShaderProfile, "motion",
                                           std::vector<u8>(path.begin(), path.end()));
    }
}

// bbport: the preload loads a program's permutations only through the pipelines that use them.
// A motion-capable draw first makes the ordinary variant of its stages to inspect their
// resources and then draws with the motion variant: no pipeline uses the ordinary one, so it
// was never loaded, and every session translated it again at the first such draw (owner save,
// Cathedral Ward: 58 shaders, ~80 ms in the frame after the load) and stored it under yet
// another index. Here every cached permutation of a loaded program is taken in: the indices
// left empty and those past the last one used.
u32 PipelineCache::FillPermutations(bool motion) {
    u32 filled = 0;
    for (auto& [hash, program] : program_cache) {
        if (!program) {
            continue;
        }
        for (size_t idx = 0;; ++idx) {
            if (idx < program->modules.size() && program->modules[idx].module) {
                continue;
            }
            std::vector<u8> meta_blob;
            Storage::DataBase::Instance().Load(Storage::BlobType::ShaderMeta,
                                               fmt::format("{:#018x}", HashCombine(hash, idx)),
                                               meta_blob);
            if (meta_blob.empty()) {
                if (idx >= program->modules.size()) {
                    break;
                }
                continue;
            }
            try {
                Serialization::Archive ar{std::move(meta_blob)};
                Shader::Info info{};
                std::optional<Shader::Gcn::FetchShaderData> fetch;
                Shader::StageSpecialization spec{};
                size_t perm_idx{};
                if (!LoadShaderMeta(ar, info, fetch, spec, perm_idx) || perm_idx != idx ||
                    info.pgm_hash != program->info.pgm_hash) {
                    continue;
                }
                const auto& rt = spec.runtime_info;
                if (!motion && ((rt.hw_stage == Shader::HwStage::Vertex && rt.hw.vs.motion_vectors) ||
                                (rt.hw_stage == Shader::HwStage::Fragment && rt.hw.fs.motion_vectors))) {
                    continue;
                }
                spec.info = &program->info;
                if (std::ranges::find(program->modules, spec, &Program::Module::spec) !=
                    program->modules.end()) {
                    continue; // already loaded under another index
                }
                std::vector<u32> spv;
                Storage::DataBase::Instance().Load(
                    Storage::BlobType::ShaderBinary,
                    Serialization::ShaderBinaryName(program->info.pgm_hash, idx), spv);
                if (spv.empty()) {
                    continue;
                }
                program->InsertPermut(CompileSPV(spv, instance.GetDevice()), std::move(spec), idx);
                ++filled;
            } catch (const std::exception&) {
            }
        }
    }
    return filled;
}

// The pipelines only use the device while they are built for the preload (no guest memory, no
// command buffers), and the driver's pipeline cache is synchronized by the driver.
u32 PipelineCache::BuildPreloaded(std::vector<PreloadJob>& jobs) {
    if (jobs.empty()) {
        return 0;
    }
    // One core is left to the rest of the start; BB_PRELOAD_THREADS=1 builds them one by one.
    u32 threads = std::clamp(std::thread::hardware_concurrency(), 2u, 17u) - 1;
    if (const char* env = std::getenv("BB_PRELOAD_THREADS"); env && *env) {
        threads = std::clamp<u32>(u32(std::strtoul(env, nullptr, 10)), 1u, 64u);
    }
    threads = std::min<u32>(threads, u32(jobs.size()));

    std::atomic<size_t> next{0};
    const auto build = [&] {
        for (size_t i; (i = next.fetch_add(1, std::memory_order_relaxed)) < jobs.size();) {
            auto& job = jobs[i];
            if (job.compute) {
                job.compute_pipeline = std::make_unique<ComputePipeline>(
                    instance, scheduler, desc_heap, profile, *pipeline_cache, job.compute_key,
                    *job.infos[0], job.modules[0], job.compute_sdata, true);
            } else {
                job.graphics = std::make_unique<GraphicsPipeline>(
                    instance, scheduler, desc_heap, profile, job.graphics_key, *pipeline_cache,
                    job.infos, job.runtime_infos, job.fetch_shader, job.modules,
                    job.graphics_sdata, true);
            }
        }
    };
    {
        std::vector<std::jthread> pool;
        for (u32 t = 1; t < threads; ++t) {
            pool.emplace_back(build);
        }
        build();
    }

    // As before: a pipeline the driver could not build is left to compile at first use.
    u32 failed = 0;
    for (auto& job : jobs) {
        if (job.compute) {
            if (job.compute_pipeline && job.compute_pipeline->IsValid()) {
                compute_pipelines[job.compute_key] = std::move(job.compute_pipeline);
            } else {
                compute_pipelines.erase(job.compute_key);
                ++failed;
            }
        } else if (job.graphics && job.graphics->IsValid()) {
            graphics_pipelines[job.graphics_key] = std::move(job.graphics);
        } else {
            graphics_pipelines.erase(job.graphics_key);
            ++failed;
        }
    }
    std::printf("Pipeline cache: %zu pipelines built on %u threads\n", jobs.size(), threads);
    return failed;
}

void PipelineCache::Sync() {
    Storage::DataBase::Instance().Close();
}

} // namespace Vulkan

namespace Shader {

void Info::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer info{ar};

    info.Write(this, sizeof(InfoPersistent));
    info.Write(flattened_ud_buf);
    srt_info.Serialize(ar);
}

bool Info::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader info{ar};

    info.Read(this, sizeof(Shader::InfoPersistent));
    info.Read(flattened_ud_buf);

    return srt_info.Deserialize(ar);
}

void Gcn::FetchShaderData::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer fetch{ar};
    ar.Grow(6 + attributes.size() * sizeof(VertexAttribute));

    fetch.Write(size);
    fetch.Write(vertex_offset_sgpr);
    fetch.Write(instance_offset_sgpr);
    fetch.Write(attributes);
}

bool Gcn::FetchShaderData::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader fetch{ar};

    fetch.Read(size);
    fetch.Read(vertex_offset_sgpr);
    fetch.Read(instance_offset_sgpr);
    fetch.Read(attributes);

    return true;
}

void PersistentSrtInfo::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer srt{ar};

    srt.Write(this, sizeof(*this));
    if (walker_func_size) {
        srt.Write(reinterpret_cast<void*>(walker_func), walker_func_size);
    }
}

bool PersistentSrtInfo::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader srt{ar};

    srt.Read(this, sizeof(*this));

    if (walker_func_size) {
        // bbport: a size from a damaged record: never look at bytes past its end (from
        // Jgamrot/yharnam-pc a19f1545).
        if (walker_func_size > ar.Remaining()) {
            walker_func = nullptr;
            throw Serialization::CorruptData{};
        }
        walker_func = RegisterWalkerCode(ar.CurrPtr(), walker_func_size);
        ar.Advance(walker_func_size);
    }

    return true;
}

void StageSpecialization::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer spec{ar};

    spec.Write(start);
    spec.Write(runtime_info);

    spec.Write(bitset.to_string());

    if (fetch_shader_data) {
        spec.Write(sizeof(*fetch_shader_data));
        fetch_shader_data->Serialize(ar);
    } else {
        spec.Write(size_t{0});
    }

    spec.Write(vs_attribs);
    spec.Write(buffers);
    spec.Write(images);
    spec.Write(fmasks);
    spec.Write(samplers);
}

bool StageSpecialization::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader spec{ar};

    spec.Read(start);
    spec.Read(runtime_info);

    std::string bits{};
    spec.Read(bits);
    bitset = std::bitset<MaxStageResources>(bits);

    u64 fetch_data_size{};
    spec.Read(fetch_data_size);

    if (fetch_data_size) {
        Gcn::FetchShaderData fetch_data;
        fetch_data.Deserialize(ar);
        fetch_shader_data = fetch_data;
    }

    spec.Read(vs_attribs);
    spec.Read(buffers);
    spec.Read(images);
    spec.Read(fmasks);
    spec.Read(samplers);

    return true;
}

} // namespace Shader
