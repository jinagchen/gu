from common import *
import difflib

def transform(name,s):
 def sub(a,b,n=1):
  nonlocal s
  assert s.count(a)==n,(name,a,s.count(a));s=s.replace(a,b)
 def before(a,b,n=1):sub(a,b+'\n    '+a,n)
 def after(a,b,n=1):sub(a,a+'\n    '+b,n)
 if name.endswith('check-mixed.py'):
  sub('in command], cwd=ROOT,','in command], cwd=run if label == "bench" else ROOT,')
  sub('"--job-metrics", run / "job.json"],','"--job-metrics", run / "job.json", "--observe", "detail"],')
 elif name.endswith('main.cpp'):
  sub('(config.benchmark.limits.workers + 2ULL) * 16384;', '(config.benchmark.limits.workers + 2ULL) * 16384 + probe::bytes;')
  after('observation::enabled = true;', 'probe::enabled=true;')
  after('target.reset();','if(observation_memory){probe::save(observation::origin.load());observation::streams.store(probe::next.load());}')
 elif name.endswith('observation.hpp'):
  after('#pragma once','#include "probe.hpp"')
  # Keep detail metrics, defer all telemetry to per-thread buffers. No synchronous file I/O in observation scopes.
  s=s[:s.index('struct Stream')] + '''inline thread_local QueryMetrics demand;
inline void RecordDemand(U id) noexcept {
 const auto& d=demand;
 probe::log("demand",id,d.logical_block_demands,d.disk_delta_rows,d.scanned_rows,d.refine_demands);
 probe::log("demand2",d.cache_hits,d.cache_misses,d.scanned_segments,d.graph_segments,d.version_demands);
}
inline void RecordResources(U ns,U cpu,const EngineStats& st) noexcept {
 probe::log("cpu",ns,cpu,st.memory_accounted_bytes,st.background_reads_submitted,st.io_read_bytes_completed);
}
''' + s[s.index('enum Phase'):]
  after('const auto now = Now();','probe::put(now,"phase",static_cast<U>(next));')
  s=s[:s.index('        thread_local Stream stream;')]+'''        probe::log(kind,ordinal,event.start-zero,event.since-zero,event.seq,event.checkpoint);
        probe::log(event.reason,event.input,event.output,event.requested,event.granted,event.stage);
        U i=0;
        for (const auto& m:event.metrics){
            if(m.ns||m.issued)probe::log("metric",i,m.ns,m.issued,m.bytes,m.dispatch_ns);
            ++i;
        }
    }
};
}
'''
 elif name.endswith('runner.cpp'):
  after('const auto dispatched = Elapsed(origin_);','probe::id=ordinal;probe::log("dispatch",scheduled,dispatched,request_size_,free_size_,active_);')
  after('++request_size_;','probe::log("enqueue",request_size_,free_size_,active_);')
  after('++rejection_size_;','probe::log("reject",request_size_,free_size_,active_);')
  after('++active_;','probe::id=request.ordinal;probe::log("take",request_size_,free_size_,active_,index);')
  before('PublishLocked(index);','probe::log("release_worker",request_size_,free_size_,active_,index);')
  after('slot.timing.api_start_ns = Elapsed(origin_);','probe::log("begin_api",*slot.timing.api_start_ns);',2)
  after('slot.timing.completed_ns = Elapsed(origin_);','probe::log("end_api",slot.timing.completed_ns);',2)
  before('const auto result = target_.Stats();','probe::log("sample");')
  after('const auto stats_collection_ns = Elapsed(stats_started);','probe::log("sample_end",stats_collection_ns);')
  after('phase.FinishTiming();','probe::log("drained");',s.count('phase.FinishTiming();'))
  after('report.end_stats = std::get<EngineStats>(after);','probe::log("counters",report.end_stats.published_sequence,report.end_stats.checkpoint_sequence,report.end_stats.view_generation);')
  after('if (index != 0) free_[free_size_++] = index;', 'probe::log("result_free",request_size_,free_size_,active_,index);')
 elif name.endswith('engine.cpp'):
  for shared in (True,False):
   tag='S' if shared else 'X';suffix='_shared' if shared else ''
   gate='const std::lock_guard gate(admission_);\n        view_.lock'+suffix+'();'
   sub(gate,f'''probe::log("{tag}_ask");
        const std::lock_guard gate(admission_);
        probe::log("gate");probe::log("view_ask");view_.lock{suffix}();probe::log("view");probe::log("gate_leave");''')
   for instant in ([False,True] if shared else [False]):
    v='std::try_to_lock' if instant else 'deadline';method='try_lock_shared()' if instant else f'try_lock{suffix}_until(deadline)'
    sub(f'''const std::unique_lock gate(admission_, {v});
        return gate.owns_lock() && view_.{method};''',f'''probe::log("{tag}_ask",{int(instant)});
        const std::unique_lock gate(admission_, {v});
        if(!gate.owns_lock()){{probe::log("gate_fail");return false;}}
        probe::log("gate");probe::log("view_ask");const bool got=view_.{method};
        probe::log(got?"view":"view_fail");probe::log("gate_leave");return got;''')
   sub(f'{{ view_.unlock{suffix}(); }}',f'{{ probe::log("view_leave");view_.unlock{suffix}();probe::log("view_free"); }}')
  after('void Engine::Impl::MaintenanceLoop() {','probe::log("worker",options.maintenance_interval.count(),options.maintenance_settle_flush,options.merge_min_bytes,options.preserve_base_on_merge,options.compact_delta);')
  before('if (governor->Mode() == BudgetMode::rebuild) {\n            // Another','probe::log("tick",static_cast<unsigned>(governor->Mode()));')
  start=s.index('void Engine::Impl::MaintenanceLoop()');end=s.index('Result<std::unique_ptr<Engine>> Engine::Open',start)
  part=s[start:end];post='const auto guard = poll_view();' if 'poll_view' in part else 'const std::shared_lock guard(mutex, std::try_to_lock);'
  assert part.count(post)==2
  for n in [1,2]:part=part.replace(post+'\n            if (!guard.owns_lock()) continue;',f'''probe::log("poll",{n});
            {post}
            probe::log("poll_result",guard.owns_lock());
            if (!guard.owns_lock()) {{probe::log("skip",{n});continue;}}''',1)
  assert part.count('"poll_result"')==2
  for n,cond in enumerate(['!guard.owns_lock()','std::holds_alternative<Error>(restored)','recovery_required || !delta','governor->Mode() == BudgetMode::rebuild'],3):part=part.replace(f'if ({cond}) continue;',f'if ({cond}) {{probe::log("skip",{n});continue;}}')
  s=s[:start]+part+s[end:]
  after('capacity = delta->SlotCapacity();','probe::log("state",published_sequence,manifest.checkpoint_sequence,manifest.generation,committed,capacity);')
  after('const bool needs_slot = checkpoint_due && CheckpointNeedsMerge(segments);','probe::log("policy",committed,trigger,settled,segments,needs_slot);')
  before('if (needs_slot || segments > options.max_delta_segments ||','probe::log("merge_test",segments,options.max_delta_segments,recycle_pending.load());')
  for what,tag in [('Checkpoint','checkpoint'),('Compaction','compaction')]:
   after(f'Engine::Impl::Run{what}(MaintenanceClock::time_point deadline) {{',f'probe::log("{tag}_start");probe::End end_task{{"task_end"}};')
   after(f'maintenance_test::Observe(maintenance_test::Event::{tag}_started, deadline);','probe::log("serial");')
   before(f'constexpr auto waiting = "{what} timed out waiting to publish";', 'probe::log("publishing");')
  sub('std::lock_guard<std::mutex> publication(publication_mutex);','probe::log("pub_ask");probe::End pub_end{"pub_end"};std::lock_guard<std::mutex> publication(publication_mutex);probe::log("pub_lock");',3)
  before('records.reserve(newest.size());','probe::log("cp_materialize",newest.size());')
  after('auto appended = wal->Append(frame);','probe::log("appended");')
  after('auto synced = wal->Sync();','probe::log("synced");')
  after('frozen = delta->CommittedCount();','probe::log("capture",target,frozen,manifest.generation);')
  after('auto switched = governor->TrySwitchMode(mode);','probe::log("budget",static_cast<unsigned>(mode),std::holds_alternative<Error>(switched));')
  after('auto reservation = governor->TryReserve({MemoryRegion::workspace, estimate});','probe::log("workspace",estimate,std::holds_alternative<Error>(reservation));')
  after('void Engine::Impl::RecycleDue(std::size_t limit) {','probe::log("recycle",limit);probe::End recycle_end{"recycled"};')
  before('auto read = ReadAllRows(*source, source_view, materialized, workspace->Charge().bytes,','probe::log("read",input_rows);')
  after('const auto published = PublishManifest(directory, next, cancellation, &replacement_attempted);','probe::log("adopt",next.generation);')
  before('const auto published = PublishManifest(directory, next, cancellation, &replacement_attempted);','probe::log("manifest",next.generation);')
  after('++checkpoints_completed;', 'probe::log("cp",published_sequence,manifest.checkpoint_sequence,manifest.generation,delta->CommittedCount(),manifest.segment_count);')
  after('++compactions_completed;', 'probe::log("merged",published_sequence,manifest.checkpoint_sequence,manifest.generation,delta->CommittedCount(),manifest.segment_count);')
  after('auto reserved = delta->ReserveSlot();','probe::log("slot",published_sequence,manifest.checkpoint_sequence,delta->CommittedCount(),manifest.generation,std::holds_alternative<Error>(reserved));')
  after('published_sequence = sequence;', 'probe::log("commit",sequence);')
  after('Result<EngineStats> Engine::Stats() const try {','probe::log("stats");probe::End end_stats{"stats_end"};')
  after('stopping.store(true);','probe::log("stop");',s.count('stopping.store(true);'))
  before('return first_result;', 'probe::log("closed");')
 elif name.endswith('delta.cpp'):
  s='#include "../benchmark/probe.hpp"\n'+s
  after('Result<SlotId> DeltaLayer::ReserveSlot() {','probe::log("reserve",reserved_,committed_,options_.slot_capacity);')
 elif name.endswith('segment_writer.cpp') or name.endswith('publish.cpp'):
  s='#include "../benchmark/probe.hpp"\n'+s
  before('const bool flushed = FlushFileBuffers(file) != 0;', 'probe::log("flush");')
  after('const bool flushed = FlushFileBuffers(file) != 0;', 'probe::log("flushed",flushed);')
  if name.endswith('publish.cpp'):
   before('if (!ReplaceFileW(current_path.c_str(), current_temp.c_str(), backup.c_str(),', 'probe::log("replace",manifest.generation);')
   sub('code);\n    }\n\n    return result;', 'code);\n    }\n    probe::log("current",manifest.generation);\n    return result;')
  else:
   before('auto adjacency = BuildAdjacency(flat, count, request.dimension, request.layout.max_degree,','probe::log("graph",count);')
   before('const auto graph_path = request.staging_directory / "graph.bin";','probe::log("write_graph");')
   after('artifact.staged_bytes = graph_bytes + version_physical + encoded_metadata.size();','probe::log("staged",count);')
 return s

def generate(b,a):
 root=b/'diag'/a/'source';code={};diff=[]
 for n in ['tools/benchmark/check-mixed.py','tools/benchmark/main.cpp','src/benchmark/observation.hpp','src/benchmark/runner.cpp','src/engine/engine.cpp','src/index/delta.cpp','src/index/segment_writer.cpp','src/index/publish.cpp','src/benchmark/probe.hpp']:
  f=root/n;original=f.read_text(encoding='utf8') if f.exists() else '';new=transform(n,original) if original else (b/'scripts/probe.hpp').read_text()
  assert new!=original;code[f]=new
  diff.extend(difflib.unified_diff(original.splitlines(True),new.splitlines(True),fromfile='a/'+n if original else '/dev/null',tofile='b/'+n))
 return code,''.join(diff)

def instrument(b):
 frozen(b/'meta/decomposition.json');docs={}
 for a in 'AB':
  assert tree(b/'diag'/a/'source')==read(old[a]/'meta/Debug-orig-source.json');docs[a]=generate(b,a)
 for a,(code,diff) in docs.items():
  for p,s in code.items():p.write_text(s,encoding='utf8',newline='\n')
  (b/'scripts'/('instrument-'+a+'.patch')).write_text(diff,encoding='utf8',newline='\n')
 save(b/'meta/overhead.json',dict(storage='16 x 6144 x 64 B + lane/control/TLS margin, actual charge in probe header + original 163840. No budget increase. ~6.2 MiB; first touch and steady_clock calls, estimated 15000-25000 records; shutdown export outside measurement but inside Job. Wall-clock perturbation not assumed negligible.',launcher='same CTest discovered Python argv directly, patched diagnostic copy adds --observe detail only to online bench Job and cwd=run, no change to negative or score'))
if __name__=='__main__':instrument(P(sys.argv[1]).resolve())
