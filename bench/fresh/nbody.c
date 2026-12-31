#include <stdio.h>
#include <math.h>
#include <sys/mman.h>
typedef struct { double x,y,z,vx,vy,vz,mass; } Body;
int main(void) {
  Body *bodies=mmap(0,5*sizeof(Body),PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  for(long i=0;i<5;i++) {
    bodies[i].x=(double)i*2.0; bodies[i].y=(double)(i%2)*0.5; bodies[i].z=(double)(i%3)*0.25;
    bodies[i].vx=0.0; bodies[i].vy=(double)i*0.01; bodies[i].vz=0.0; bodies[i].mass=0.001+(double)i*0.0001;
  }
  for(long step=0;step<2000000;step++) {
    for(long i=0;i<5;i++) for(long j=i+1;j<5;j++) {
      double dx=bodies[i].x-bodies[j].x,dy=bodies[i].y-bodies[j].y,dz=bodies[i].z-bodies[j].z;
      double d2=dx*dx+dy*dy+dz*dz;
      double mag=0.01/(d2*sqrt(d2));
      bodies[i].vx-=(dx*bodies[j].mass)*mag; bodies[i].vy-=(dy*bodies[j].mass)*mag; bodies[i].vz-=(dz*bodies[j].mass)*mag;
      bodies[j].vx+=(dx*bodies[i].mass)*mag; bodies[j].vy+=(dy*bodies[i].mass)*mag; bodies[j].vz+=(dz*bodies[i].mass)*mag;
    }
    for(long i=0;i<5;i++) { bodies[i].x+=0.01*bodies[i].vx; bodies[i].y+=0.01*bodies[i].vy; bodies[i].z+=0.01*bodies[i].vz; }
  }
  double sum=0.0;
  for(long i=0;i<5;i++) sum+=(bodies[i].x+bodies[i].y+bodies[i].z)*(double)(i+1);
  printf("%ld\n",(long)(sum*1000.0));
  return 0;
}
