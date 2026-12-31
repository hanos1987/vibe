#include <stdio.h>
#include <stdint.h>
int main(void) {
  long best = 0, longest = 0;
  for (long i = 1; i < 1000000; i++) {
    uint64_t n = (uint64_t)i;
    long length = 0;
    while (n != 1) {
      if (n % 2 == 0) n /= 2;
      else n = 3 * n + 1;
      length++;
    }
    if (length > longest) { longest = length; best = i; }
  }
  printf("%ld %ld\n", best, longest);
  return 0;
}
