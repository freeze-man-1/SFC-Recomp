// Differential fuzz: recompiled original vs native port (same RAM, registers, cycles).
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"
#include <ps2_recompiled_functions.h>
#include <cstdio>
#include <cstring>
#include <functional>
#include <random>
#include <vector>
struct SfcNativePort { uint32_t address; PS2Runtime::RecompiledFunction fn; PS2Runtime::RecompiledFunction *original; const char *name; };
extern SfcNativePort g_sfcNativePorts[]; extern const size_t g_sfcNativePortCount;
static uint64_t g_cycles, g_dueAfter;
bool PS2Runtime::eeCheckpointDue(uint32_t c) noexcept { g_cycles += c; return g_dueAfter && g_cycles >= g_dueAfter && (g_dueAfter = 0, true); }
uint32_t g_fuzzIntercepted;
uint8_t PS2Runtime::Load8(uint8_t*,R5900Context*,uint32_t){abort();} uint16_t PS2Runtime::Load16(uint8_t*,R5900Context*,uint32_t){abort();}
uint32_t PS2Runtime::Load32(uint8_t*,R5900Context*,uint32_t){abort();} uint64_t PS2Runtime::Load64(uint8_t*,R5900Context*,uint32_t){abort();}
__m128i PS2Runtime::Load128(uint8_t*,R5900Context*,uint32_t){abort();}
void PS2Runtime::Store8(uint8_t*,R5900Context*,uint32_t,uint8_t){abort();} void PS2Runtime::Store16(uint8_t*,R5900Context*,uint32_t,uint16_t){abort();}
void PS2Runtime::Store32(uint8_t*,R5900Context*,uint32_t,uint32_t){abort();} void PS2Runtime::Store64(uint8_t*,R5900Context*,uint32_t,uint64_t){abort();}
void PS2Runtime::Store128(uint8_t*,R5900Context*,uint32_t,__m128i){abort();}
PS2Runtime::RecompiledFunction PS2Runtime::lookupFunction(uint32_t){abort();}
bool PS2Runtime::replaceFunction(uint32_t,RecompiledFunction){abort();}
using Fn=PS2Runtime::RecompiledFunction;
static std::vector<std::pair<uint32_t,Fn>> orig;
void PS2Runtime::handleBreak(uint8_t*,R5900Context*){printf("break\n");abort();}
bool PS2Runtime::dispatchGuestBranch(uint8_t*m,R5900Context*c,uint32_t t,uint32_t,uint32_t ft,GuestBranchKind,const char*){
 g_cycles+=8; for(auto&o:orig)if(o.first==t){c->pc=t;o.second(m,c,this);return c->pc==ft;} printf("missing callee %x\n",t);abort();}
static PS2Runtime*RT; static std::vector<uint8_t> A(PS2_RAM_SIZE),B(PS2_RAM_SIZE); static std::mt19937_64 R(12345);
static uint32_t rnd(uint32_t n){return (uint32_t)(R()%n);}
static std::vector<std::pair<uint32_t,Fn>> tab; static Fn at(uint32_t pc){for(auto&t:tab)if(t.first==pc)return t.second;return nullptr;}
static R5900Context*mk(){auto*c=(R5900Context*)aligned_alloc(64,(sizeof(R5900Context)+63)/64*64);memset((void*)c,0,sizeof*c);return c;}
static constexpr uint32_t RA=0x123450,LO=0x100000,SPAN=0x3000;
static bool run(uint8_t*m,R5900Context*c,uint32_t pc,Fn f,bool native){c->pc=pc;f(m,c,RT);int guard=0;
 while(c->pc!=RA){ if(++guard>100000)return false; Fn r=native?at(c->pc):nullptr; (r?r:f)(m,c,RT);} return true;}
static long test(const char*name,uint32_t pc,Fn orig,Fn nat,const std::function<void(R5900Context*)>&setup,bool yields,long N,bool isVoid=false){
 static R5900Context*a=mk(),*b=mk(); long bad=0;
 for(long i=0;i<N;i++){ memset((void*)a,0,sizeof*a); for(int k=1;k<32;k++)a->r[k]=_mm_set_epi64x(R(),R()); a->r[29]=_mm_set_epi64x(0,0x200000);a->r[31]=_mm_set_epi64x(0,RA);
  for(int k=0;k<32;k++)a->f[k]=(float)(int)rnd(1000)/7; setup(a); *b=*a; memcpy(&B[LO],&A[LO],SPAN); std::vector<uint8_t> before(&A[LO],&A[LO]+SPAN);
  uint64_t due=yields&&rnd(2)?1+rnd(200000):0; g_cycles=0;g_dueAfter=due;bool ok1=run(A.data(),a,pc,orig,false);uint64_t c1=g_cycles; g_cycles=0;g_dueAfter=due;bool ok2=run(B.data(),b,pc,nat,true);uint64_t c2=g_cycles;g_dueAfter=0;
  bool ok=ok1&&ok2&&c1==c2&&!memcmp(&A[LO],&B[LO],SPAN)&&(isVoid||GPR_U64(a,2)==GPR_U64(b,2));
  for(int k:{16,17,18,19,20,21,22,23,28,29,30,31})ok=ok&&!memcmp(&a->r[k],&b->r[k],16); for(int k=20;k<32;k++)ok=ok&&!memcmp(&a->f[k],&b->f[k],4);
  if(!ok&&bad++<3)printf("  %s MISMATCH #%ld ret %llx/%llx cyc %llu/%llu mem %d due %llu ok %d%d\n",name,i,(unsigned long long)GPR_U64(a,2),(unsigned long long)GPR_U64(b,2),(unsigned long long)c1,(unsigned long long)c2,memcmp(&A[LO],&B[LO],SPAN),(unsigned long long)due,ok1,ok2);
  if(i%64==0)for(uint32_t k=0;k<SPAN;k++)A[LO+k]=(uint8_t)R(); }
 printf("%-20s %ld runs, %ld mismatches\n",name,N,bad);return bad;}
int main(int ac,char**av){ long N=ac>1?atol(av[1]):200000; RT=(PS2Runtime*)calloc(1,sizeof(PS2Runtime)+64);
 orig={
#include "originals.inc"
 };
 auto O=[&](uint32_t p){for(auto&o:orig)if(o.first==p)return o.second;abort();};
 for(size_t i=0;i<g_sfcNativePortCount;i++)tab.push_back({g_sfcNativePorts[i].address,g_sfcNativePorts[i].fn});
 for(size_t i=0;i<g_sfcNativePortCount;i++){auto&p=g_sfcNativePorts[i];for(auto&o:orig)if(o.first==p.address)*p.original=o.second;}
 auto S=[&](R5900Context*c,int r,uint64_t v){c->r[r]=_mm_set_epi64x(0,(long long)(int64_t)(int32_t)v);};
 auto addr=[&](uint32_t base){uint32_t al[]={1,8,16,16};uint32_t a=al[rnd(4)];return base+rnd(512)/a*a;};
 auto len=[&]{return rnd(8)==0?rnd(2500):rnd(120);};
 auto str=[&](uint32_t a,uint32_t n,int alpha){for(uint32_t k=0;k<n;k++)A[a+k]=(uint8_t)(1+rnd(alpha));A[a+n]=0;};
 long bad=0;
 bad+=test("memset",0x1dc270,O(0x1dc270),at(0x1dc270),[&](auto*c){S(c,4,addr(LO));S(c,5,R());S(c,6,len());},true,N);
 bad+=test("memcpy",0x1dc0c8,O(0x1dc0c8),at(0x1dc0c8),[&](auto*c){S(c,4,addr(LO));S(c,5,addr(rnd(4)?LO+0x1000:LO));S(c,6,len()%2000);},true,N);
 bad+=test("memmove",0x1dc174,O(0x1dc174),at(0x1dc174),[&](auto*c){S(c,4,addr(LO));S(c,5,addr(rnd(4)?LO+0x1000:LO));S(c,6,len()%2000);},true,N);
 bad+=test("strlen",0x1dc85c,O(0x1dc85c),at(0x1dc85c),[&](auto*c){uint32_t a=addr(LO);str(a,len(),255);S(c,4,a);},false,N);
 bad+=test("strcpy",0x1dc744,O(0x1dc744),at(0x1dc744),[&](auto*c){uint32_t a=addr(LO+0x1000);str(a,len()%2000,255);S(c,4,addr(LO));S(c,5,a);},false,N);
 bad+=test("strcmp",0x1dc5f8,O(0x1dc5f8),at(0x1dc5f8),[&](auto*c){uint32_t a=addr(LO),b=addr(LO+0x1000),n=rnd(150);str(a,n,255);memcpy(&A[b],&A[a],n+1);A[b+n+1]=(uint8_t)R();if(rnd(2))A[b+rnd(n+1)]=(uint8_t)R();A[b+200]=0;S(c,4,a);S(c,5,b);},false,N);
 bad+=test("strchr",0x1dc458,O(0x1dc458),at(0x1dc458),[&](auto*c){uint32_t a=addr(LO);str(a,len(),255);S(c,4,a);S(c,5,rnd(256));},false,N);
 bad+=test("SetQuadColor",0x1cdf28,O(0x1cdf28),at(0x1cdf28),[&](auto*c){S(c,5,LO+rnd(64)*16);S(c,10,rnd(6));},false,N,true);
 bad+=test("SetQuadTexCoords",0x1cde20,O(0x1cde20),at(0x1cde20),[&](auto*c){S(c,5,LO+rnd(64)*16);S(c,6,rnd(6));},false,N,true);
 auto wstr=[&](uint32_t a,uint32_t n,int alpha){for(uint32_t k=0;k<n;k++){uint16_t v=1+rnd(alpha);memcpy(&A[a+2*k],&v,2);}uint16_t z=0;memcpy(&A[a+2*n],&z,2);};
 auto put=[&](uint32_t a,uint32_t v){memcpy(&A[a],&v,4);};
 auto T=[&](const char*n,uint32_t pc,const std::function<void(R5900Context*)>&f,bool isVoid=false){bad+=test(n,pc,O(pc),at(pc),f,false,N,isVoid);};
 put(0x31686C,LO+0x2800);{uint32_t v=LO+0x2800;memcpy(&B[0x31686C],&v,4);}
 auto tok=[&](R5900Context*c,uint32_t save){uint32_t a=LO+rnd(300),d=LO+0x1000+rnd(16);str(a,rnd(60),6);str(d,rnd(5),5);put(save,rnd(4)?a+rnd(5):0);S(c,4,rnd(2)?a:0);S(c,5,d);S(c,6,save);};
 T("strtok_r",0x1e01d8,[&](auto*c){tok(c,LO+0x2000);}); T("strtok",0x1e01b0,[&](auto*c){tok(c,LO+0x285c);});
 T("wcslen",0x1e0460,[&](auto*c){uint32_t a=LO+2*rnd(64);wstr(a,rnd(90),65535);S(c,4,a);});
 T("wcscpy",0x1e0400,[&](auto*c){uint32_t a=LO+0x1000+2*rnd(16);wstr(a,rnd(90),65535);S(c,4,LO+2*rnd(16));S(c,5,a);});
 T("wcscat",0x1e02f8,[&](auto*c){uint32_t a=LO+0x1000+2*rnd(16),d=LO+2*rnd(16);wstr(a,rnd(90),65535);wstr(d,rnd(60),65535);S(c,4,d);S(c,5,a);});
 T("wcscmp",0x1e03a8,[&](auto*c){uint32_t a=LO+2*rnd(16),b=LO+0x1000+2*rnd(16),n=rnd(20);wstr(a,n,3);memcpy(&A[b],&A[a],2*n+2);if(rnd(2))wstr(b,rnd(20),3);S(c,4,a);S(c,5,b);});
 T("wcschr",0x1e0370,[&](auto*c){uint32_t a=LO+2*rnd(16);wstr(a,rnd(30),20);S(c,4,a);S(c,5,rnd(24));});
 T("strstr",0x1e0138,[&](auto*c){uint32_t a=LO+rnd(16),b=LO+0x1000+rnd(16);str(a,rnd(40),2);str(b,rnd(5),2);S(c,4,a);S(c,5,b);});
 T("SetQuadPositions",0x1cdc88,[&](auto*c){S(c,5,LO+rnd(64)*16);S(c,6,rnd(6));},true);
 T("SetVertexX",0x10da48,[&](auto*c){S(c,4,LO+rnd(64)*4);},true); T("SetVertexY",0x10da50,[&](auto*c){S(c,4,LO+rnd(64)*4);},true);
 auto rb=[&](R5900Context*c){uint32_t a=LO+16*rnd(16);uint32_t size=1+rnd(0x50000);uint32_t cnt=rnd(size+1);put(a,rnd(size));put(a+4,cnt);put(a+8,size);S(c,4,a-0x50000);uint32_t k=rnd(4);S(c,5,k==0?rnd(0x60000):k==1?cnt-2+rnd(5):k==2?size-cnt-2+rnd(5):R());};
 auto rbo=[&](R5900Context*c){rb(c);S(c,5,LO+0x800);};
 T("readBufBeginPut",0x2eef08,rbo); T("readBufEndPut",0x2eef38,rb); T("readBufBeginGet",0x2eef80,rbo); T("readBufEndGet",0x2eefc8,rb); T("readBufReset",0x2eeff0,rb,true);
 auto obj=[&](R5900Context*c){S(c,4,LO+16*rnd(64));S(c,5,R());};
 T("videoDecGetState",0x2ecda0,obj); T("videoDecSetState",0x2ecda8,obj); T("videoDecAbort",0x2ecd90,obj,true); T("videoDecReset",0x2ecd40,obj,true);
 auto vo=[&](R5900Context*c){uint32_t a=LO+16*rnd(64),size=1+rnd(8);put(a+4,R());put(a+8,rnd(size));put(a+12,rnd(size+1));put(a+16,size);S(c,4,a);};
 T("voBufReset",0x2ed6c0,vo,true); T("voBufIsFull",0x2ed6d0,vo); T("voBufIsEmpty",0x2ed7a0,vo); T("voBufDecCount",0x2ed810,vo,true); T("voBufGetTag",0x2ed7b0,vo);
 T("SetNextScreen",0x1cda08,obj,true);
 printf("total mismatches %ld\n",bad);return bad!=0;}
