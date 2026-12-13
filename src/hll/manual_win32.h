#ifndef ALICEHUB_MANUAL_WIN32_H
#define ALICEHUB_MANUAL_WIN32_H

#include <stdbool.h>
#include <stdint.h>
#pragma push_macro("ERROR")
#pragma push_macro("NOGDI")
#pragma push_macro("WIN32_LEAN_AND_MEAN")
#undef ERROR
#define NOGDI
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#pragma pop_macro("WIN32_LEAN_AND_MEAN")
#pragma pop_macro("NOGDI")
#pragma pop_macro("ERROR")

static inline bool open_manual_win32(const wchar_t *path)
{
	return (INT_PTR)ShellExecuteW(NULL, L"open", path, NULL, NULL, SW_SHOWNORMAL) > 32;
}

#endif
