// Runs Python as a program of its own: the server is another process, as on
// the PC. Android only runs what came installed with the app, under a name
// like libpy.so.
#include <Python.h>
int main(int argc, char **argv) { return Py_BytesMain(argc, argv); }
