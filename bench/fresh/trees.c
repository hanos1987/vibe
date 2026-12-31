#include <stdio.h>
#include <sys/mman.h>
typedef struct Node { struct Node *left, *right; long value; } Node;
Node *build(Node *arena, long *next, long depth, long value) {
  Node *p=arena+(*next)++;
  p->value=value;
  if(depth>0) { p->left=build(arena,next,depth-1,value*2+1); p->right=build(arena,next,depth-1,value*2+2); }
  else { p->left=0; p->right=0; }
  return p;
}
long walk(Node *p) {
  if(!p->left) return p->value;
  return p->value+walk(p->left)+walk(p->right);
}
int main(void) {
  Node *arena=mmap(0,24*131071,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  long sum=0;
  for(long i=0;i<300;i++) { long next=0; Node *root=build(arena,&next,16,i); sum+=walk(root); }
  printf("%ld\n",sum);
  return 0;
}
