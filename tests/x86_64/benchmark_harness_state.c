#include <stdlib.h>
struct Pair {
    int lo;
    int hi;
};
int reverse_packed(struct Pair *value) {
    if (value->lo != 7 || value->hi != 42) {
        abort();
    }
    value->hi += 1;
    return value->lo + value->hi;
}
int stateful_branch(long *value) {
    if (*value != 3) {
        abort();
    }
    *value += 1;
    return *value;
}
int main(void) { return 0; }
