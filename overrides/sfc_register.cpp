// Builds without the recompiled originals (SFC_ORIGINALS=OFF) take the function table from here instead of register_functions.cpp.
#ifdef SFC_NO_ORIGINALS
#include "sfc_native_register.inc"
#endif
