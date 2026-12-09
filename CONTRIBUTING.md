# Contributing to Tuner'sBay

This is a weekend community project for learning how ECU maps work. You can contribute code, an explanation, a translation, a small teaching file or a report about what happened on your computer.

## Report a problem or suggest an improvement

Search existing issues for the file format, menu command or platform first. When starting a report, include the app version, operating system and CPU architecture. Say what you opened, what you clicked, what you expected and what you saw. For an interface change, describe the task you were trying to complete. [Issue forms](https://github.com/acetuning/free-tuning-editor/issues/new/choose)

For an import or map-recognition report, a tiny example is often more informative than a whole binary. Include the expected file offset, dimensions, data type, byte order and scale when known. Distinguish the address used by the ECU from the byte offset in the supplied file. Share fixtures you made yourself or have permission to redistribute. The workshop examples are available for this purpose. [Teaching files](examples) · [Format coverage](docs/formats.md)

For a security concern, follow the private contact procedure. [Security reports](SECURITY.md)

## Work on a change

1. Start from the repository's `main` branch and create a branch for your change.
2. Install the development tools and build both local helpers. [Development setup](README.md#run-from-source)
3. Make the smallest change that demonstrates the fix or implements the proposed behavior. For parser and detection changes, include a synthetic case with a known address, value or shape. For UI work, try the interaction in the native app and name the platform you tested.
4. Run the tests relevant to the change, then run `python -m pytest`. For a Rust change, also run `cargo test --locked --manifest-path native/detector/Cargo.toml`.
5. Open a pull request describing the user-visible result, the checks you ran and any platforms you could not test. Link the original issue if there is one.

The Python desktop code is in `tunersbay/`. The Rust readers and detector live in `native/detector/`. User guides in `docs/` are also displayed in the app, so keep menu names and examples consistent with the interface. An edit to a tutorial can be tested by following it with the synthetic workshop open. [Workshop](docs/workshop.md)

Contributions to the editor are distributed under its GPL-3.0-or-later license. Include the source and license information for any third-party material you propose adding. [License](LICENSE) · [Third-party notices](THIRD_PARTY.md) · [Community conduct](CODE_OF_CONDUCT.md)
