#include "cm_startup_policy.h"

#include <windows.h>

#include <cassert>

int main() {
  HRESULT com_result = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
  assert(SUCCEEDED(com_result) || com_result == S_FALSE);
  assert(!ShouldShowCmWindowAtStartup(true));
  assert(ShouldShowCmWindowAtStartup(false));
  assert(!IsWindowVisible(nullptr));
  HWND window = CreateWindowExW(0, L"STATIC", L"", WS_POPUP, 0, 0, 1, 1,
                                nullptr, nullptr, GetModuleHandle(nullptr), nullptr);
  assert(window != nullptr);
  assert(ApplyCmTaskbarPolicy(window));
  DestroyWindow(window);
  CoUninitialize();
  return 0;
}
