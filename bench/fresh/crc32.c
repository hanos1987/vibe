#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
int main(void) {
  long n=50000000;
  unsigned char *data=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t *table=mmap(0,1024,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  for(long i=0;i<256;i++) {
    uint32_t c=(uint32_t)i;
    for(long j=0;j<8;j++) {
      if(c&1) c=(c>>1)^3988292384u;
      else c>>=1;
    }
    table[i]=c;
  }
  uint32_t state=1;
  for(long i=0;i<n;i++) { state=state*1664525u+1013904223u; data[i]=(unsigned char)(state>>24); }
  uint32_t crc=4294967295u;
  for(long i=0;i<n;i++) crc=(crc>>8)^table[(crc^data[i])&255];
  printf("%ld\n",(long)(crc^4294967295u));
  return 0;
}
