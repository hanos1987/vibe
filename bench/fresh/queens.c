#include <stdio.h>
#include <stdint.h>
long solve(uint64_t mask, uint64_t cols, uint64_t left, uint64_t right) {
  if (cols == mask) return 1;
  uint64_t available = mask & ~(cols | left | right);
  long total = 0;
  while (available != 0) {
    uint64_t bit = available & (0 - available);
    available -= bit;
    total += solve(mask, cols | bit, (left | bit) << 1, (right | bit) >> 1);
  }
  return total;
}
int main(void) { printf("%ld\n", solve(16383, 0, 0, 0)); return 0; }
