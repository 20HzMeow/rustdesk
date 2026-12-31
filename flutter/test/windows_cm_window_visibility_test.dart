import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_hbb/common.dart' hide isWindows;
import 'package:flutter_hbb/main.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  tearDown(() {
    desktopType = null;
    cmWindowVisibility.value = 'default';
  });

  test('silent mode never reaches the window manager', () async {
    desktopType = DesktopType.cm;
    cmWindowVisibility.value = 'silent';
    final calls = <String>[];
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(const MethodChannel('window_manager'),
        (call) async {
      calls.add(call.method);
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(
        const MethodChannel('window_manager'), null));
    for (var i = 0; i < 3; ++i) {
      await showCmWindow();
      await showCmWindow(isStartup: true);
    }
    expect(calls, isEmpty);
  });

  test('isSilentCmWindow only for a silent windows CM', () {
    desktopType = DesktopType.cm;
    cmWindowVisibility.value = 'default';
    expect(isSilentCmWindow, isFalse);
    cmWindowVisibility.value = 'silent';
    if (isWindows) {
      expect(isSilentCmWindow, isTrue);
    } else {
      expect(isSilentCmWindow, isFalse);
    }
    desktopType = DesktopType.main;
    expect(isSilentCmWindow, isFalse);
  });
}
