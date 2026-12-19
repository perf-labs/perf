#include <stdlib.h>
struct Packed {
    int first;
    int second;
};
int packed_fields(struct Packed *value) {
    if (value->second != 42) {
        abort();
    }
    value->first += 1;
    return value->first + value->second;
}
int main(void) { return 0; }
