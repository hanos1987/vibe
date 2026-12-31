#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
int main(void) {
  long size=4194304,n=2000000;
  long *keys=mmap(0,size*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *values=mmap(0,size*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t state=1;
  for(long i=0;i<n;i++) {
    state=state*1664525u+1013904223u;
    long key=(long)state+1;
    long slot=(long)(((uint64_t)key*2654435761u)%(uint64_t)size);
    while(keys[slot]!=0 && keys[slot]!=key) slot=(slot+1)%size;
    keys[slot]=key; values[slot]=i+1;
  }
  state=1;
  long sum=0;
  for(long i=0;i<n;i++) {
    state=state*1664525u+1013904223u;
    long key=(long)state+1;
    long slot=(long)(((uint64_t)key*2654435761u)%(uint64_t)size);
    while(keys[slot]!=0 && keys[slot]!=key) slot=(slot+1)%size;
    sum+=values[slot];
  }
  printf("%ld\n",sum);
  return 0;
}
