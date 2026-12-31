#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
int main(void) {
  long n=80000000;
  unsigned char *data=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *hist=mmap(0,26*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t state=1;
  for(long i=0;i<n;i++) {
    state=state*1664525u+1013904223u;
    uint32_t v=(state>>24)%32;
    if(v<26) data[i]=(unsigned char)(v+97);
    else if(v==26) data[i]=10;
    else data[i]=32;
  }
  long words=0, lines=0, inword=0;
  for(long i=0;i<n;i++) {
    unsigned char c=data[i];
    if(c==10) lines++;
    if(c>=97 && c<=122) { hist[(long)c-97]++; if(inword==0) words++; inword=1; }
    else inword=0;
  }
  long sum=0;
  for(long i=0;i<26;i++) sum+=hist[i]*(i+1);
  printf("%ld %ld\n",words+lines,sum);
  return 0;
}
