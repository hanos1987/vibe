#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
int main(void) {
  long n = 12000;
  unsigned char *a = mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  unsigned char *b = mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *prev = mmap(0,(n+1)*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *curr = mmap(0,(n+1)*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t state = 1;
  for (long i=0;i<n;i++) {
    state = state * 1664525u + 1013904223u;
    a[i] = (unsigned char)((state >> 24) % 26);
    state = state * 1664525u + 1013904223u;
    b[i] = (unsigned char)((state >> 24) % 26);
  }
  for (long j=0;j<=n;j++) prev[j]=j;
  for (long i=1;i<=n;i++) {
    curr[0]=i;
    for (long j=1;j<=n;j++) {
      long cost = a[i-1] != b[j-1] ? 1 : 0;
      long v=prev[j]+1;
      if (curr[j-1]+1<v) v=curr[j-1]+1;
      if (prev[j-1]+cost<v) v=prev[j-1]+cost;
      curr[j]=v;
    }
    long *tmp=prev; prev=curr; curr=tmp;
  }
  printf("%ld\n",prev[n]);
  return 0;
}
