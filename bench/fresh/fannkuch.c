#include <stdio.h>
#include <sys/mman.h>
int main(void) {
  long n=10;
  long *perm=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *work=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long *count=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  for(long i=0;i<n;i++) perm[i]=i;
  long r=n,checksum=0,maxflips=0,index=0;
  for(;;) {
    while(r>1) { count[r-1]=r; r--; }
    for(long i=0;i<n;i++) work[i]=perm[i];
    long flips=0;
    while(work[0]!=0) {
      long k=work[0],i=0,j=k;
      while(i<j) { long t=work[i]; work[i]=work[j]; work[j]=t; i++; j--; }
      flips++;
    }
    if(flips>maxflips) maxflips=flips;
    if(index%2==0) checksum+=flips; else checksum-=flips;
    for(;;) {
      if(r==n) { printf("%ld %ld\n",checksum,maxflips); return 0; }
      long first=perm[0];
      for(long i=0;i<r;i++) perm[i]=perm[i+1];
      perm[r]=first;
      count[r]--;
      if(count[r]>0) break;
      r++;
    }
    index++;
  }
}
