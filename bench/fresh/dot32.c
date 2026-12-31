#include <stdio.h>
#include <sys/mman.h>
int main(void) {
  long n=1000000;
  float *x=mmap(0,n*4,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  float *y=mmap(0,n*4,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  for(long i=0;i<n;i++) { x[i]=(float)(i%100)/100.0f; y[i]=(float)(i%73)/100.0f; }
  float total=0.0f;
  for(long r=0;r<150;r++) {
    float dot=0.0f;
    for(long i=0;i<n;i++) { dot+=x[i]*y[i]; y[i]+=0.001f*x[i]; }
    total+=dot;
  }
  float ysum=0.0f;
  for(long i=0;i<n;i++) ysum+=y[i];
  printf("%ld\n",(long)(total+ysum));
  return 0;
}
