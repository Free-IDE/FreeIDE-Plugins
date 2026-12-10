# Inert `.fpk` test fixture

`tiny.fpk` is a deterministic ZIP32 fixture with root `plugin.json` and `plugin.dll`. The module contains only the text `INERT TEST FIXTURE: not a native module`, so it cannot activate as a native FreeIDE plugin. Its manifest declares `test.example` version `1.0.0`, target `windows-x86_64-msvc`, ABI `fixture-abi`, and a valid side panel metadata shape.

Tests inspect ZIP bytes and manifest declarations, never load or execute this file, and never download real releases. Tests create malformed variants in temporary directories. This fixture intentionally checks package/catalog inspection without claiming native ABI or activation validation.
