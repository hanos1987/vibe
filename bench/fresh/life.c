#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
int main(void) {
  long n=512;
  unsigned char *a=mmap(0,n*n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  unsigned char *b=mmap(0,n*n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t state=1;
  for(long i=0;i<n*n;i++) { state=state*1664525u+1013904223u; a[i]=(unsigned char)((state>>31)&1); }
  for(long step=0;step<160;step++) {
    for(long y=0;y<n;y++) for(long x=0;x<n;x++) {
      long count=0;
      for(long dy=-1;dy<2;dy++) for(long dx=-1;dx<2;dx++) if(dx!=0 || dy!=0) {
        long yy=(y+dy+n)%n, xx=(x+dx+n)%n;
        count+=a[yy*n+xx];
      }
      unsigned char alive=0;
      if(count==3 || (count==2 && a[y*n+x]!=0)) alive=1;
      b[y*n+x]=alive;
    }
    unsigned char *tmp=a; a=b; b=tmp;
  }
  long sum=0;
  for(long i=0;i<n*n;i++) sum+=(long)a[i]*(i+1);
  printf("%ld\n",sum);
  return 0;
}
