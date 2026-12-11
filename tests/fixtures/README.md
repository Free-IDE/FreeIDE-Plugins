# Inert `.fpk` test fixture

`tiny.fpk` is a deterministic ZIP32 fixture with root `plugin.json` and `plugin.dll`. The module contains only the text `INERT TEST FIXTURE: not a native module`, so it cannot activate as a native FreeIDE plugin. Its manifest declares `test.example` version `1.0.0`, target `windows-x86_64-msvc`, ABI `fixture-abi`, and a valid side panel metadata shape.

Tests inspect ZIP bytes and manifest declarations, never load or execute this file, and never download real releases. Tests create malformed variants in temporary directories. This fixture intentionally checks package/catalog inspection without claiming native ABI or activation validation.

`native.hpk` was created with the official upstream `hpk bundle` executable from `/tmp/freeide-pluginkit-native/prebuilt/hpk/linux-aarch64-gnu/hpk`. It contains independent Windows x64 and Android arm64 payloads for `test.example` 1.0.0, ABI `fixture-abi`, declaring `freeide.editor-extensions` and `freeide.settings-pages`. Both module files contain only inert text. No archive writer was used to create this fixture; tests write ZIPs only to produce hostile mutations. The catalog checks the upstream bundle index and target digest algorithm without extracting or executing payloads.
