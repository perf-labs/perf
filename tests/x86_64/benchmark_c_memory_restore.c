int deref_then_null(int **pp) {
    int *p = *pp;
    *pp = 0;
    return *p;
}
int main(void) { return 0; }
