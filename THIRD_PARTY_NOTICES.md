# Third-party notices

## DeepSeek Harness account OAuth protocol

The optional DeepSeek account provider interoperates with the account OAuth
protocol implemented by DeepSeek Harness in its MIT-licensed
`@deepseek-ai/dsh-deepseek-account-platform` package
(<https://www.npmjs.com/package/@deepseek-ai/dsh-deepseek-account-platform>).
No source code from that package is bundled here; Freefall implements the
PKCE browser flow and its login/status/logout commands in Python. DeepSeek and
DeepSeek Harness are not affiliated with this fork.

## Opensky local-command phrases

The scroll phrases in [`src/freefall/instant_phrases.json`](src/freefall/instant_phrases.json) are copied from the `up` and `down` entries of Opensky's `app/phrases.json` at commit `681c344058454774bbb8d00927e08e4a4d6b3d6c` (https://github.com/saadkamal/opensky). Regional variants were merged under their base language code by Freefall. Spanish tab and zoom phrases were added by Freefall.

Opensky is distributed under the MIT License:

```text
MIT License

Copyright (c) 2026 Saad Kamal and Opensky contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
