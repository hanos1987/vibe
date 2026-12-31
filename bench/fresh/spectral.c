#include <stdio.h>
#include <math.h>
#include <sys/mman.h>
double a(long i,long j) { long k=i+j; return 1.0/(double)((k*(k+1))/2+i+1); }
void multiply(double *src,double *dst,long n,long transpose) {
  for(long i=0;i<n;i++) {
    double sum=0.0;
    for(long j=0;j<n;j++) {
      if(transpose==0) sum+=a(i,j)*src[j];
      else sum+=a(j,i)*src[j];
    }
    dst[i]=sum;
  }
}
int main(void) {
  long n=2500;
  double *u=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  double *v=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  double *t=mmap(0,n*8,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  for(long i=0;i<n;i++) u[i]=1.0;
  for(long k=0;k<10;k++) { multiply(u,t,n,0); multiply(t,v,n,1); multiply(v,t,n,0); multiply(t,u,n,1); }
  double uv=0.0,vv=0.0;
  for(long i=0;i<n;i++) { uv+=u[i]*v[i]; vv+=v[i]*v[i]; }
  printf("%ld\n",(long)(sqrt(uv/vv)*1000000000.0));
  return 0;
}
