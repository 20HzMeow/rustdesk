import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_hbb/common.dart';
import 'package:flutter_hbb/main.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  tearDown(() {
    desktopType = null;
    cmWindowVisibility.value = 'default';
  });

  test('ordinary password sessions do not request the CM window', () async {
    desktopType = DesktopType.cm;
    cmWindowVisibility.value = 'silent';
    final calls = <String>[];
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(const MethodChannel('window_manager'),
        (call) async {
      calls.add(call.method);
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(
        const MethodChannel('window_manager'), null));
    try {
      for (var i = 0; i < 3; ++i) {
        await showCmWindow();
        await showCmWindow(isStartup: true);
      }
      expect(calls, isEmpty);
    } finally {
      cmWindowVisibility.value = 'default';
      await showCmWindow();
    }
    expect(calls, contains('show'));
    expect(calls, contains('focus'));
  });

  test('pending local requests and disabled mode can show the window',
      () async {
    desktopType = DesktopType.cm;
    for (final mode in ['default']) {
      cmWindowVisibility.value = mode;
      expect(isSilentCmWindow, isFalse);
    }
    desktopType = DesktopType.main;
    cmWindowVisibility.value = 'silent';
    expect(isSilentCmWindow, isFalse);
    desktopType = DesktopType.cm;
    cmWindowVisibility.value = 'silent';
    expect(isSilentCmWindow, isTrue);
  });
}
