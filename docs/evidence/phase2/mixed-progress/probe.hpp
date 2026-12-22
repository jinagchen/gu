#pragma once
#include "../benchmark/observation.hpp"
#include <condition_variable>
#include <mutex>
#include <windows.h>
namespace agent_io::probe {
using namespace std::chrono_literals;
using U=std::uint64_t;
struct Entry { U time,tid,id;const char* event; U a,b,c,d,e,f; };
inline Entry buf[12000];
inline std::atomic<unsigned> tail{};
inline thread_local U id=9999;
inline void log(const char* name,U a=0,U b=0,U c=0,U d=0,U e=0,U f=0) noexcept {
 auto i=tail.fetch_add(1,std::memory_order_relaxed);
 if(i<std::size(buf)) buf[i]={observation::Now(),GetCurrentThreadId(),id,name,a,b,c,d,e,f};
}
inline bool inject=false;
inline std::atomic<unsigned> cp{},reject{};
inline std::mutex mu;
inline std::condition_variable cv;
inline bool need=false,held=false,exempt=false;
inline auto limit(){return observation::Clock::time_point(std::chrono::nanoseconds(observation::origin.load()))+6s;}
inline void rendezvous(){
 if(!inject||!cp||observation::Clock::now()>=limit())return;
 if(reject&&!exempt){exempt=true;log("free_tick");return;}
 std::unique_lock guard(mu);need=true;log("meet");
 if(!cv.wait_until(guard,(std::min)(limit(),observation::Clock::now()+200ms),[]{return held;})){need=false;log("miss_meet");}
}
inline void release(){if(inject){std::lock_guard g(mu);need=false;held=false;cv.notify_all();}}
inline void writer(){
 if(!inject)return;std::unique_lock g(mu);if(!need)return;
 held=true;log("held");cv.notify_all();
 if(!cv.wait_until(g,(std::min)(limit(),observation::Clock::now()+20ms),[]{return !need;})){log("expired");held=false;need=false;}
 log("released");
}
inline void save(){
 auto z=observation::origin.load();auto n=tail.load();std::FILE* out=nullptr;
 if(fopen_s(&out,"probe.csv","wx")!=0)std::abort();
 std::fprintf(out,"%llu,%u,%u,%zu\n",z,n,n>12000?n-12000:0,sizeof(buf));
 for(unsigned i=0;i<n&&i<12000;++i){auto& v=buf[i];std::fprintf(out,"%lld,%llu,%llu,%s,%llu,%llu,%llu,%llu,%llu,%llu\n",static_cast<long long>(v.time-z),v.tid,v.id,v.event,v.a,v.b,v.c,v.d,v.e,v.f);}
 if(std::fclose(out))std::abort();
}
}
