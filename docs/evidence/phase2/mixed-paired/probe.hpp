#pragma once
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <windows.h>
namespace agent_io::probe {
using U=std::uint64_t;
struct E {U t,id;const char* name;U a,b,c,d,e;};
struct alignas(64) Lane {U tid=0,used=0,padding[6]{};E events[6144];};
inline Lane lanes[16]{};
inline std::atomic<unsigned> next{},lost{};
inline thread_local U id=9999;
inline bool enabled=false;
inline constexpr U bytes=sizeof(lanes)+sizeof(next)+sizeof(lost)+sizeof(enabled)+16*(sizeof(id)+sizeof(unsigned)+64);
inline U now() noexcept {return static_cast<U>(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());}
inline void put(U t,const char* name,U a=0,U b=0,U c=0,U d=0,U e=0) noexcept {
 if(!enabled)return;
 thread_local unsigned slot=next.fetch_add(1,std::memory_order_relaxed);
 if(slot>=16 || lanes[slot].used>=6144){++lost;return;}
 auto& l=lanes[slot];if(!l.used)l.tid=GetCurrentThreadId();
 l.events[l.used++]={t,id,name,a,b,c,d,e};
}
inline void log(const char* name,U a=0,U b=0,U c=0,U d=0,U e=0) noexcept {put(now(),name,a,b,c,d,e);}
struct End {const char* name;~End(){log(name);}};
inline void save(U z){
 std::FILE* f=nullptr;if(fopen_s(&f,"probe.csv","wx"))std::abort();
 U n=0;for(auto& l:lanes)n+=l.used;
 std::fprintf(f,"%llu,%llu,%u,%llu\n",z,n,lost.load(),bytes);
 for(auto& l:lanes)for(U i=0;i<l.used;++i){auto& v=l.events[i];
  std::fprintf(f,"%lld,%llu,%llu,%s,%llu,%llu,%llu,%llu,%llu\n",static_cast<long long>(v.t)-static_cast<long long>(z),l.tid,v.id,v.name,v.a,v.b,v.c,v.d,v.e);
 }
 if(std::ferror(f)||std::fclose(f))std::abort();
}
}
