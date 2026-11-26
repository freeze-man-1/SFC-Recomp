// The last IOP modules the game loads. Each one's EE-side client is already native, so nothing ever talks to them:
//   SIO2MAN, DBCMAN, SIO2D, DS2U_S1: the controller driver chain behind libpad2. scePad2Init/CreateSocket/Read/
//     GetState/GetButtonInfo/GetButtonProfile (0x2E2450-0x2E2940) are replaced in slpm_65967_override.cpp and read
//     the host pad directly.
//   CDVDSTM: the CD stream device. Movies read through sceCdSt* (0x2FF750-0x2FFAC8), which are runtime stubs.
//   MCMAN, MCSERV: memory cards. sceMc* (0x20DA58-0x20F188) are runtime stubs over the host mc0/mc1 folders.
// A traced run from the title screen to a battle made no RPC to any of them. With these, every module the game asks
// for (LoadIopModules, 0x115400) is answered on the host and the IOP emulator loads and runs no code.
#include "ps2_runtime.h"

#include <iostream>

void registerSfcIop(PS2Runtime &runtime)
{
    for (const char *module : {"SIO2MAN.IRX", "DBCMAN.IRX", "SIO2D.IRX", "DS2U_S1.IRX", "CDVDSTM.IRX", "MCMAN.IRX", "MCSERV.IRX"})
        runtime.provideIopModuleNatively(module);
    std::cerr << "[sfc-iop] controller, CD stream and memory card modules answered natively" << std::endl;
}
