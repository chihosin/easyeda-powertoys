# Sources and licenses

This project adapts the architecture, interfaces, algorithms and test methods of
KiCad Monkey and KiCad Cruncher. The original MIT notice and permission text
are in [LICENSE](LICENSE). The upstream source reference is
`c85d679c8de4bbba2abe9d966185f7d45cc93556`. The original EasyEDA port was
developed in the checkout based on `13c1ea58128a487adce26d35231e62f2d46a24d3`.

Newstroke by Vladimir Uryvaev is distributed under CC0-1.0. The glyph subset
and its [provenance](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/fab/NOTICE.txt) ship with the
SDK and are compiled into the native text renderer. The GLB viewer uses
the HTML resource under the SDK's fab/solid package.

The desktop editor and its CLI are supplied by the user. Product and service
names identify the supported file formats and integrations. No third-party
board project, customer exports, desktop installer or router is bundled.

The separate easyeda-kitherm distribution includes selected KiTherm sources
under GPL-3.0-or-later. See its [notices](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/NOTICE.md).
Neither the SDK, Cruncher nor the standalone executable embeds KiTherm.

The Python compatibility inventory is qualified against a local source snapshot.
The two revisions above identify its history. They do not identify uncommitted
files. Keep the reference file digests with the external qualification record.
User scripts, comparison boards, original design files and editor receipts stay
outside all distributions. Test results do not grant redistribution rights.
