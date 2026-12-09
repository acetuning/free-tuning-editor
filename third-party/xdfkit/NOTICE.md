# xdfkit 0.1.7

Tuner’sBay invokes the unmodified xdfkit command-line program to decode WinOLS KP map packs locally. The program and its source are licensed under the GNU Lesser General Public License, version 3 or later. The source commit is `7697aec466c770342b0c8820291dbfdec70c6cec`. [Upstream source at v0.1.7](https://github.com/nyetlabs/xdfkit/tree/v0.1.7) · [Upstream binary releases](https://github.com/nyetlabs/xdfkit/releases/tag/v0.1.7)

`COPYING.LESSER` and `COPYING` contain the upstream license texts. `GO-LICENSE` covers the Go runtime linked into the executable. Additional component licenses and notices are under `licenses/`.

`xdfkit-0.1.7-source.zip` contains the corresponding source for the distributed command, its module definitions, embedded assets, upstream build scripts and the exact source dependencies from `go mod vendor` at the pinned commit. The archive omits external ECU test corpora, optional test fixtures, CI configuration and test files. The archive SHA-256 is `a18bbdb88a6040bd5689062fd3930aac1a62bfed5b46c52231c0a0d5f052ba77`.

With Go 1.26.4 or newer available locally, run `python scripts/build_kp.py --from-source` to rebuild from that archive with network module resolution disabled. Alternatively, unzip the archive, open a terminal in the extracted directory and run the following command.

```sh
go build -mod=vendor -trimpath -buildvcs=false -ldflags "-s -w -X go.nyet.org/xdfkit/api.Version=0.1.7" ./cmd/xdfkit
```

The editor locates the helper at `tunersbay/bin/xdfkit.exe` on Windows and `tunersbay/bin/xdfkit` on macOS and Linux. A locally rebuilt executable can replace that file.
