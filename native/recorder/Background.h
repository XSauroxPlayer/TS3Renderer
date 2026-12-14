// Background.h - background mode of TS3Rec.asi: the game runs behind the windows of someone using the PC (see
// background.cpp).
#pragma once

namespace ts3bg {

typedef void (*LogFn)(const char* fmt, ...);

// Called once by the control thread before any other hook, after MH_Initialize. Turns the mode on when the output
// folder holds background.txt (then deleted); returns whether it is on.
bool Start(const char* dir, LogFn log);

// Called by the control thread every 100 ms: finds the game's window, guards the foreground, takes input.txt.
void Tick();

}  // namespace ts3bg
