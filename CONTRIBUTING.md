# Contributing

Discuss substantial changes with the maintainers before investing in an implementation. Keep changes focused, explain the behavior and run relevant checks. Do not submit secrets or customer data.

The [development section](README.md#development) covers the local stack and checks. The model writes each Answer and EtchBI formats, saves and shares it. Do not add product checks that reject or rewrite an Answer; judgments about quality belong in `backend/evaluation/`.

## Sign-off

Sign off each commit with a `Signed-off-by: Your Name <your.email@example.com>` trailer, for example with `git commit -s`. By adding it, you certify the [Developer Certificate of Origin, version 1.1](https://developercertificate.org/). This contribution policy is proposed and not yet confirmed.

For security concerns follow [Security](SECURITY.md), rather than filing a public issue. Contributions are made under the project [license](LICENSE).
