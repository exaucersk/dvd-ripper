# Changelog

## [0.4.0](https://github.com/exaucersk/dvd-ripper/compare/v0.3.1...v0.4.0) (2026-12-30)


### Features

* provide an AppImage that needs neither Python nor uv ([#20](https://github.com/exaucersk/dvd-ripper/issues/20)) ([8a5f44d](https://github.com/exaucersk/dvd-ripper/commit/8a5f44dcd210c6d70b53c24d64ea3a260006f6d1))

## [0.3.1](https://github.com/exaucersk/dvd-ripper/compare/v0.3.0...v0.3.1) (2026-12-30)


### Bug Fixes

* make the notification sound loud enough to notice ([#18](https://github.com/exaucersk/dvd-ripper/issues/18)) ([008e647](https://github.com/exaucersk/dvd-ripper/commit/008e647fda28c46cbf6b939d67569cfa9ccf82cf))

## [0.3.0](https://github.com/exaucersk/dvd-ripper/compare/0.2.0...v0.3.0) (2026-12-30)


### Features

* add application icon ([384933b](https://github.com/exaucersk/dvd-ripper/commit/384933b055c0a54b1819fb9a025c7dc8df92a10c))
* add command to create an application menu entry ([da35630](https://github.com/exaucersk/dvd-ripper/commit/da3563087c5e68a85e2d3320336aa42e504346e7))
* add desktop GUI for reviewing and naming titles before ripping ([703cc42](https://github.com/exaucersk/dvd-ripper/commit/703cc420eb7b6600e40bc480d601e35816f57b2b))
* show rip progress on the taskbar icon ([fc4f7ff](https://github.com/exaucersk/dvd-ripper/commit/fc4f7ff5e22e7486e819251ee7f5d322b95f85e8))


### Bug Fixes

* command line: rip the titles that were scanned; discs with short extras could yield the wrong title before ([703cc42](https://github.com/exaucersk/dvd-ripper/commit/703cc420eb7b6600e40bc480d601e35816f57b2b))
* command line: detect failed scans and rips, require 9 GB per disc instead of per episode, eject the selected drive, and remove partial files on Ctrl+C ([703cc42](https://github.com/exaucersk/dvd-ripper/commit/703cc420eb7b6600e40bc480d601e35816f57b2b))
* keep episode numbers fixed when a rip fails ([5f66d40](https://github.com/exaucersk/dvd-ripper/commit/5f66d40a263ca54184df5036a2b540d32c0ddfc3))
