#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
void sort(long *a, long lo, long hi) {
  if(lo>=hi) return;
  long pivot=a[(lo+hi)/2], i=lo, j=hi;
  while(i<=j) {
    while(a[i]<pivot) i++;
    while(a[j]>pivot) j--;
    if(i<=j) { long t=a[i]; a[i]=a[j]; a[j]=t; i++; j--; }
  }
  if(lo<j) sort(a,lo,j);
  if(i<hi) sort(a,i,hi);
}
int main(void) {
  long n=2000000;
  long *a=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  uint32_t state=1;
  for(long i=0;i<n;i++) { state=state*1664525u+1013904223u; a[i]=(long)state; }
  sort(a,0,n-1);
  uint64_t sum=0;
  for(long i=0;i<n;i++) sum+=(uint64_t)a[i]*(uint64_t)(i+1);
  printf("%ld\n",(long)(sum%1000000007u));
  return 0;
}
