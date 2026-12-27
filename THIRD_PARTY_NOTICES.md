# Third-party notices (FlowGate v0.1)

FlowGate itself is licensed under the [MIT License](LICENSE).

| Component | Where | Copyright | License |
| --- | --- | --- | --- |
| [Phosphor Icons](https://github.com/phosphor-icons/core) | `client/shared/iconData.ts`, `client/src/main/components/MdViewer.vue` | Phosphor Icons | MIT; [full text](third_party/licenses/phosphor-LICENSE.txt) |
| [AnyAscii 0.3.3](https://pypi.org/project/anyascii/0.3.3/) | Installed from `server/requirements.txt` | Hunter WB | ISC; [full text](third_party/licenses/anyascii-0.3.3-LICENSE.txt) |

The web build writes `dist/THIRD_PARTY_NOTICES.txt` with the license texts of the
npm packages it bundles. Python packages keep their own license files in
site-packages; `psycopg2-binary` is LGPL with exceptions and `certifi` is MPL-2.0.
Check their terms before distributing a built Docker image.

## Earlier v0.1 releases

The tags `v0.1.0` and `v0.1.1` install Unidecode (GPL-2.0-or-later), and `v0.1.1`
lacks the Phosphor license text. Use the head of this branch instead of those tags,
especially when redistributing a built image.
