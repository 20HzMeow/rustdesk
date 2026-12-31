#ifndef RUNNER_CM_STARTUP_POLICY_H_
#define RUNNER_CM_STARTUP_POLICY_H_

#include <windows.h>
#include <shobjidl_core.h>

// Windows CM leaves initial visibility to Flutter until a request needs attention.
inline bool ShouldShowCmWindowAtStartup(bool is_cm_page) {
  return !is_cm_page;
}

// Returns false if the taskbar entry could not be removed.
inline bool ApplyCmTaskbarPolicy(HWND window) {
  ITaskbarList* taskbar_list = nullptr;
  HRESULT hr = CoCreateInstance(CLSID_TaskbarList, nullptr, CLSCTX_INPROC_SERVER,
                                IID_ITaskbarList, reinterpret_cast<void**>(&taskbar_list));
  if (FAILED(hr)) {
    return false;
  }
  hr = taskbar_list->HrInit();
  if (SUCCEEDED(hr)) {
    taskbar_list->DeleteTab(window);
  }
  taskbar_list->Release();
  return SUCCEEDED(hr);
}

#endif  // RUNNER_CM_STARTUP_POLICY_H_
