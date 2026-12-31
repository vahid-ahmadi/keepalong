# Software inside Keepalong.app

Keepalong is under the MIT licence (see LICENSE). The app also contains:

- **whisper.cpp and ggml**, MIT licence, Copyright (c) 2023-2026 The ggml authors. https://github.com/ggml-org/whisper.cpp
- **cpp-httplib**, MIT licence, Copyright (c) 2025 Yuji Hirose, inside whisper.cpp's server. https://github.com/yhirose/cpp-httplib
- **JSON for Modern C++**, MIT licence, Copyright (c) 2013-2022 Niels Lohmann and others, inside whisper.cpp's server. https://github.com/nlohmann/json
- **miniaudio** (David Reid) and **stb_vorbis** (Sean Barrett), public domain, inside whisper.cpp's server.
- **Python**, Python Software Foundation licence. https://docs.python.org/3/license.html
- **Libraries inside Python**: OpenSSL, expat, libffi, zlib, libmpdec, bzip2, xz (liblzma), ncurses, libedit and SQLite. Their licences are in
  the `licences` folder next to this file. SQLite and liblzma need no notice.
- **Python packages**, each with its licence in its `.dist-info` folder under `runtime/python/lib`.

Speech models are not included. Apple's come from macOS. The Whisper models (MIT, OpenAI) are downloaded only when you choose one.

**tinyasr** is not included either. It is a separate program with its own models, under the GNU General Public License, version 3 or later.
If you choose it, Keepalong downloads it unchanged from its author, https://github.com/dkaraush/tinyasr, where its source code is, and runs it as
a program of its own. Its speech detector is Silero VAD (MIT).

## MIT licence of whisper.cpp, ggml, cpp-httplib and JSON for Modern C++

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
