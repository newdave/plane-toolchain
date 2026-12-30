"""Paths, template text and the fixed names the installer writes into a project."""

from pathlib import Path


SOURCE = Path(__file__).resolve().parents[2]

TEMPLATES = SOURCE / "templates/project"
# The shipped skills live in the root skills folder; templates/project/skills links to it. Read
# the real path, because the release archives carry the files and not the link.
SKILLS = SOURCE / "skills"

RECEIPT = ".plane/install.json"

MARKER = "<!-- plane-toolchain:begin"

BLOCK = (TEMPLATES / "AGENTS.md").read_text()

# Plane block as installed by PTC-48, before the awaiting-decision rule.
LEGACY_BLOCK = (
    "<!-- plane-toolchain:begin (managed by scripts/install_project.py; edit outside this block) -->\n"
    "## Task management: Plane\n"
    "\n"
    "Plane is the authoritative system for this project's scope, acceptance criteria, dependencies and status.\n"
    "\n"
    "- Use the `plane` MCP server for every task read and write. Reread each write to verify it.\n"
    "- Do not keep a parallel backlog in repository files, TODO comments or agent todo lists.\n"
    '- Treat "tasks" or "the queue" as this project\'s Plane work items.\n'
    "- Move a work item to In Progress only while it is actively worked on.\n"
    "- Move it to Done only when its acceptance criteria are met. A merged PR alone is not Done.\n"
    "- Store specs, plans and other planning narratives as project Pages, not repository files.\n"
    "- Keep Plane endpoints, project IDs and credentials out of committed files. Non-secret values go in ignored `.plane/local.env`. The API key comes from the environment or SOPS-encrypted `.plane/plane.enc.env`.\n"
    "- Check the local switch with `.plane/plane.sh status`. Change it with `.plane/plane.sh enable` or `disable`.\n"
    "<!-- plane-toolchain:end -->\n"
)

# Every earlier Plane block, newest first, with what doctor and a repeated apply say about it.
# Update replaces these blocks and revert removes them. To support another one, save its text
# beside the template and add an entry here.
EARLIER_BLOCKS = (
    # v0.30.0.
    (
        (TEMPLATES / "AGENTS.md.v11").read_text(),
        "Plane block adds the awaiting-decision label by hand.",
    ),
    # Up to v0.29.0 (PTC-459).
    (
        (TEMPLATES / "AGENTS.md.v10").read_text(),
        "Plane block keeps a task open until its change is merged.",
    ),
    # v0.23.0 (PTC-364).
    (
        (TEMPLATES / "AGENTS.md.v9").read_text(),
        "Plane block does not yet tell agents to batch independent calls.",
    ),
    # Up to v0.22.0 (PTC-367).
    (
        (TEMPLATES / "AGENTS.md.v8").read_text(),
        "Plane block keeps merged work open until a release.",
    ),
    # Before the verification rule of decision 0007 (PTC-199).
    (
        (TEMPLATES / "AGENTS.md.v7").read_text(),
        "Plane block predates the local facade and its write-verification rule.",
    ),
    # Before the values moved from .plane/ to config/.
    (
        (TEMPLATES / "AGENTS.md.pre-config").read_text(),
        "Plane block still names .plane/ for local values (now config/).",
    ),
    # v0.2.0 to v0.5.1, for a self-hosted Plane (PTC-432).
    (
        (TEMPLATES / "AGENTS.md.v6").read_text(),
        "Plane block is from a release before v0.6.0.",
    ),
    (LEGACY_BLOCK, "Plane block predates the awaiting-decision rule."),
)

SHIM = (TEMPLATES / "plane.sh").read_text()

# The bash helpers plane.sh sources from .plane/lib/ (decision 0010). Each one is installed,
# recorded and refreshed on its own, under the receipt kind "helper/<name>".
HELPERS = {
    name: (TEMPLATES / "lib" / name).read_text()
    for name in ("localenv.sh", "release.sh", "toolchain.sh", "key.sh")
}

HELPER_PATHS = tuple(f".plane/lib/{name}" for name in HELPERS)

# SHA-256 of `shim_digest` for every earlier version of each helper, by file name, so that update
# replaces an unmodified older copy. TO ADD A VERSION: record the outgoing helper's `shim_digest`
# here with a comment naming the release, as KNOWN_SHIM_SHA256 does for plane.sh.
KNOWN_HELPER_SHA256 = {name: set() for name in HELPERS}
# v0.24.0 to v0.29.0, before a local.env behind a symlinked directory was refused (PTC-431).
KNOWN_HELPER_SHA256["localenv.sh"].add(
    "71a9810fa9348f4760acb4da4f90d72b12c0337edfafae7b4956195ccdf33c21"
)

SKILL = (SKILLS / "plane-tasks/SKILL.md").read_text(encoding="utf-8")

SELFHOSTED_SKILL = (SKILLS / "plane-tasks-selfhosted/SKILL.md").read_text(encoding="utf-8")

SELFHOSTED_SKILL_PATHS = (
    ".claude/skills/plane-tasks-selfhosted/SKILL.md",
    ".agents/skills/plane-tasks-selfhosted/SKILL.md",
)

# The section files that sit beside the plane-tasks SKILL.md. Each one is installed, recorded
# and refreshed on its own, under the receipt kind "skill/<name>"; SKILL.md keeps the kind "skill".
SKILL_SECTIONS = {
    name: (SKILLS / "plane-tasks" / name).read_text(encoding="utf-8")
    for name in (
        "verbs.md",
        "lifecycle.md",
        "layout.md",
        "intake.md",
        "planning.md",
        "removal.md",
        "config.md",
        "maintenance.md",
        "without-facade.md",
    )
}

# One copy per client: Claude Code reads .claude/skills, Codex and other agents .agents/skills.
# Each client gets SKILL.md and every section file.
SKILL_PATHS = tuple(
    f"{client}/skills/plane-tasks/{name}"
    for client in (".claude", ".agents")
    for name in ("SKILL.md", *SKILL_SECTIONS)
)

# Earlier released versions of each section file, as SHA-256 digests of the LF and CRLF forms,
# so update replaces an unchanged earlier copy. TO ADD A VERSION: when a released section file
# changes, add the outgoing file's two digests under its name.
KNOWN_SKILL_SECTION_SHA256 = {name: set() for name in SKILL_SECTIONS}
# lifecycle.md released in v0.26.0 to v0.29.0, before committed work went to Done (PTC-459),
# LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["lifecycle.md"] |= {
    "3f0df7143400b2140062d167efa3e7ab65187d72a142bb917da21de5c08d2e53",
    "43ef2d1a32c2885d50ca3068cee5dcf58cf39fe19b3b17c091054b4f0ffb187d",
}
# lifecycle.md released in v0.22.0, before merged work went to Done (PTC-367), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["lifecycle.md"] |= {
    "0f20b017f7a1d7338923b99438253beb5891d0e8b5bf5dc672048b1517e84106",
    "afd6793580eb89c1c20ea14dcaf3a05006adc160ca80ef24cf22c1d93d71b733",
}
# planning.md released in v0.22.0, before page create could attach to a task (PTC-361), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["planning.md"] |= {
    "75a37ffbc9cf89de9b874196f16e4e4aef74f01ca3acdd36696e63ec9c4d30cb",
    "5de57fdaaf3c096c182ae40a4264cce67d939a492a451b0492b7d52279db5312",
}
# verbs.md released in v0.22.0, before page create could attach to a task (PTC-361), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "6caeaba5cfcdd39186d01d9e39fcaaa7ed30df3132bf16beaea76b337b387a2d",
    "7738b4fb0a32598d4e89816d4e05cee08f3e4b885702f0c159f7efd3d43d6183",
}

# verbs.md released in v0.23.0, before the fewer-turns guidance (PTC-364) and relation delete
# (PTC-370), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "93f8cf8c3670d2f0eaf35d9f09f3719d8a011b7ea3047caa860cf158e7b8f100",
    "b8251faeffebccbe48ae055891ff7f0ae81814a47af59c7bb51f6d04fa184fc6",
}

# verbs.md released in v0.24.0, before the Page body was named body in every page verb, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "2b3dbc8c77fcb3945e8cbd89bf9d90f1f0300e93e211982b6fa50d05f5ea54c5",
    "1ade02c82388279ecbbc82deca53f7bc5a1957476cb594f5210a7ddc25efba86",
}

# intake.md released in v0.23.0, before intake delete (PTC-374), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["intake.md"] |= {
    "080ebe58b318ba684fc2c8bc18a14217d8c100b64b7e9bbdc172849d51ff0aeb",
    "ef62c30fac6f72f35bb00c06fdc3c8009075e7971963910baf62e751ed468867",
}

# intake.md released in v0.24.0, before the owner's switch moved to config.md (PTC-387), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["intake.md"] |= {
    "7a2b315ccbfbf21777d20221561c5a208192f070ee458c2978ca396fb4bb8c93",
    "868204340f2563887b63e01925483bed54cad21c79610bf17805f421610efcdf",
}

# config.md released in v0.25.0, before it listed the state and label read verbs (PTC-394), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["config.md"] |= {
    "1e9b2865122fdb3d9ebb16ff06056043a6d855c0e3d8c3099fdb0f6042cdc47c",
    "b9028ebbf0d1d2a031400b4dff1740eb7cb4e0616d55ffc45bc1f7ed69aa012d",
}

# Earlier plane-tasks-selfhosted skill versions, recognised like the list below, with the fixtures
# tests/fixtures/plane-tasks-selfhosted-SKILL.md.v<N> and the manifest
# tests/fixtures/plane-tasks-selfhosted-skill-releases.json. The current template is excluded.
# TO ADD A VERSION: keep the outgoing template here in both forms and add it to the manifest.
# Earlier plane-tasks skill versions, so revert and the outdated notice still recognise an
# installation from an earlier release. Each is the SHA-256 of a previously committed
# skills/plane-tasks/SKILL.md (git log --follow on main), in LF and CRLF
# form; the current template is excluded (it matches by text). TO ADD A VERSION: when SKILL.md
# changes, keep the outgoing template here (both forms) with a fixture under tests/fixtures;
# the test checks the set equals exactly the digests of the fixture forms. Every released tag is
# also covered: tests/fixtures/plane-tasks-skill-releases.json maps each released digest to its
# fixture, and tests/test_skill_release_manifest.py fails when a tag carries an unlisted skill, so
# after a release that changed SKILL.md add the new version to the manifest as well.
KNOWN_SELFHOSTED_SKILL_SHA256 = {
    # Self-hosted skill released in v0.23.0 to v0.29.0, before committed work went to Done, LF.
    "2acce137587dffbfa5a384466844a030d8fa8787adab14a3b84c97d3294db3ad",
    # Self-hosted skill released in v0.23.0 to v0.29.0, CRLF.
    "75689899cac5af014a392bcde78e61881f978c76c9f65382a03cbe259da73d6b",
    # Self-hosted skill released in v0.6.0 (before PTC-208 brought it up to date), LF.
    "fd11c8f3f51639082d7f8abd05f7ab92e3bb7903b8be0f4322567634343641a6",
    # Self-hosted skill released in v0.6.0, CRLF.
    "84fa57a15d523711b1af0234f593d00f0a526650308ec22d8ae1437aef9a23fe",
    # Self-hosted skill released in v0.7.0 to v0.21.1, before merged work went to Done, LF.
    "046a9a9c79e51d1ce4110e072cba67d519ceb5047ea93a559226fd0b4992d315",
    # Self-hosted skill released in v0.7.0 to v0.21.1, CRLF.
    "999b282c14b9cfbae905507565eaaf23374eb59edbbdad9190de46a40b9800be",
}

KNOWN_SKILL_SHA256 = {
    # Skill released in v0.26.0 to v0.29.0, before the HTML rule was corrected (PTC-410), LF.
    "3c4c1698327fd67dbd52dfcec6131544eb539ec2d7c661f7fc4ee5dd9c607a03",
    # Same skill, CRLF.
    "1db0baaf89b2a84fe2295adb7177e7e733df5ad8f403f0178a3b8c7ff3c427e4",
    # Skill released in v0.25.0, before the project tool (PTC-392), LF.
    "620778ffd3b2ec3b555a5474c7bdd726f74341330c9e86ad1d884e69dfdd1168",
    # Same skill, CRLF.
    "bcddb927d9a36e65f006a224f1b2ec2701210c18163dcffac5237c70cb829f5f",
    # Skill released in v0.24.0, before the help action (PTC-388), LF.
    "821659343fbdf67ffc502aeb85cd524e77b819024e05faed18cb4a185dc227fc",
    # Same skill, CRLF.
    "08919a67a26cd8d79e08edde760e52181208f6b830950d93c06b1bc3745c2986",
    # Skill released in v0.22.0 and v0.23.0 (before delete verbs, PTC-370), LF.
    "6152397055a04d05a77925e323bee33d7f23290600eda58955afca01046d6bd1",
    # Same skill, CRLF.
    "40ae99ecbf05bf884b657eedd2b7c839df1d6843e4b9faa69fb75b434ab28df6",
    # Single-file skill released in v0.20.0 to v0.21.1, before the section files (PTC-356), LF.
    "0efb76b804c5914057bbb06f1ad2ed1d6425cd230c26f851f676e92d63ddbbca",
    # Single-file skill released in v0.20.0 to v0.21.1, CRLF.
    "2e193d6b40edc063d2567e73e73d1872c20675b4a62ce5f260e7771d7b444a42",
    # Skill released in v0.16.0 to v0.19.0 (Intake through `raw`, PTC-310), LF.
    "20de655825cb88663f859875d73dd4948e28c63847c615c20e55b6c6a126a4d7",
    # Same skill, CRLF.
    "25d4e2f4b16cf137a09941e36c3749d059b6530a08d5fe2b69440be3285a38f3",
    # Skill released in v0.15.0 (before bodies were Markdown in raw), LF.
    "0c0b85219e4b71e8042f32cba29fa2df3df8fc10d35485b1706bc08d061eb9a7",
    # Skill released in v0.15.0, CRLF.
    "b27db162a102b0905e0510444558902927a7f162b9cb10438069bdd8825e70ac",
    # Skill released in v0.13.0 (before the no-facade economy section), LF.
    "3f7fa0ceac8c0c3b96f2c74b57fa69b03cb20a5c08477d78a127b21937926ea0",
    # Skill released in v0.13.0, CRLF.
    "189a3776a4ee6e0dd0cfe01d4bd1011f78f981d78607d7e66c62d25db56bca17",
    # Skill released from v0.8.0 to v0.12.1, LF.
    "d34940dec9f9bb2829b9815cef7fd140d2195b1234691dae332c0a459517417f",
    # Skill released from v0.8.0 to v0.12.1, CRLF.
    "d8d277d7d48d38a62d98d6c9866d5595768b772ce4563c582a9212c86bef3a54",
    # Skill released in v0.7.0, LF.
    "12325985f6242bdcaf9aa8d14d9dbec349aab0b82dbca5c06660011f32c2ed68",
    # Skill released in v0.7.0, CRLF.
    "721d97efff29a5c97f27e92c12fff26ee81c8d06b7c02b73e97e657721a67715",
    # Short facade skill before the no-facade economy section (PTC-263), LF.
    "a4cc16116d4746f11026155daeaa3933ef9356857a17fd4768cda5a80852661e",
    # Short facade skill before the no-facade economy section, CRLF.
    "bb76973de0eba0e7c212c32a02bc688ee0280ff64feee328c03cc9f0192ae963",
    # Skill released in v0.14.0 (still listed external-ID task flags), LF.
    "b910099920b991f750649e55658c938facb1e4af926911f383db58e6457a101c",
    # Skill released in v0.14.0, CRLF.
    "d4d60645073680ca901e1b7834281d17c3fc581c4c52c1904883fe4065c917f1",
    # Long hosted-MCP skill (PTC-198), LF.
    "83fa94ade7f0665f8d849179a9b823c173e69a38cdda475529c2658b93c089ac",
    # Long hosted-MCP skill, CRLF.
    "fadbd947fec8c2db0659a0e8bb1a9da0ccd01b3284cd1222c2fc14967df675fc",
    # Full tool catalogue skill (PTC-190), LF.
    "53c74e3ec0df8c365c78eedb9ec188fff893e4a74afbaf2b5c075c7fe7295dd0",
    # Full tool catalogue skill, CRLF.
    "d8a9a658e9d887bd1eef0a82ce366adea2a844b0afc78e0bd519dd2b797e4bbf",
    # Lean reads skill (PTC-189), LF.
    "726efabe28fa5554d49dca5b03b8db51a06552a8247517c36b64db1eb41ca1c9",
    # Lean reads skill, CRLF.
    "abe715f92f0b8abe3961f7f49361528c0fcd1b0afaa037b4f3c77284cba4fc9a",
    # Plane Cloud Pro skill (PTC-75), LF.
    "5796b8674d94d2d7e9f10b2941040c81c5d0b9fbbf9b9e2e545703201ae0759f",
    # Plane Cloud Pro skill, CRLF.
    "1749ee0b6e4fb5947f0b4d1a882b001c6345033c2a1756d10a2aaafebf54213e",
    # First Cloud skill (ad8644d), LF.
    "248a0feff78a70394e99b6f6da1fefb8fdae833f1f41ab5bf3fe03692050e181",
    # First Cloud skill, CRLF.
    "7131abc289f8668a908d0c2db068b412ecd40d8577103d9c0d6c924f2df7ef8e",
    # Last CE skill (34b8e33), LF.
    "19063f559d055c70e1d792d3a53acd425d556de52e7dfd45c68850ce83fd1517",
    # Last CE skill, CRLF.
    "43c93174a65ea6998093a20a4cec6381d54ba244f65a33765e12c54833f062ac",
    # Earlier released skill (c72e54e), LF.
    "e85070da2d1bddcba43c2b68b59a15314d1b8139cbba7c907e5780a4e05a3e91",
    # Latest released skill, CRLF.
    "39e41b28499fa858e4de94c22dcef0e709cb4290919829c436e09b23e37c90d8",
    # Earlier released skill (18027bb), LF.
    "99d85ad66741ab203e914781c8f8cdbff905574489d923d066234669f8e827d4",
    # Earlier released skill, CRLF.
    "9714c20986a5d2ec4c91772619dae8cfbf91ef9df2ceed3bf15e314ee8389e0b",
}

# SHA-256 of `shim_digest` (shim text with line endings, indentation and trailing blanks
# normalised) for every earlier shim version revert and the outdated notice accept. A target
# shfmt hook can re-indent the shim in any style (`-i N`, tabs, `-ci`); all of them hash the same.
# Any real content change hashes differently and is refused: `git checkout` (or reconcile by
# hand) .plane/plane.sh before revert. The current template is matched by SHIM_DIGESTS (its exact text by `text != content`).
# shfmt also splits one-line `{ ...; }` blocks, so the raw legacy and pre-shfmt shims differ
# from their shfmt forms. TO ADD A VERSION: when plane.sh changes, record the outgoing
# template's `shim_digest` here with a comment naming the version; it needs no fixture files.
# First run test_current_shim_is_line_safe and the whitespace-guard tests on that template: a
# digest is only safe to record if `shim_is_line_safe` is True for it.
KNOWN_SHIM_SHA256 = {
    # v0.23.0 shim, before the toolchain and key logic moved into sourced helpers (PTC-377).
    "f9600c2c140063bd6d90bfae8ad50f186865fc3335950f8e92fc966e0fa8f2bf",
    # Shim before mcp exported PLANE_PROJECT for the facade (PTC-304).
    "a6efd5fcf9424532e9e07aca99bb1ce8181f8e12e6c574733a54d7d46643eaba",
    # Shim before a relative PLANE_TOOLCHAIN was resolved against its local.env (PTC-220).
    "f2c82108546e283659d8648ae7e44903a93e324db78ac3583509c71a8141658e",
    # Shim released in v0.12.0 and v0.12.1 (PTC-432).
    "9caf87cb58e9d2c1266c92819aaedc9f7ec8550af2b8c2ccdcc308c1fc58b086",
    # Shim released in v0.11.0 (PTC-432).
    "3a78cfed00ab61072c62ef7b0b27abe72005b65489212e61153eaaa3259e9865",
    # Shim before it kept the age key variables from the toolchain (PTC-225).
    "6051b24ed9fb52f628e2fcfe8e69e5012f0ae6d23bce669319e197ec4ac72420",
    # Shim before it searched the usual deployment locations (PTC-231).
    "f648c432964de26a1a003f8e5c54635909f73e7840a86c64d99f880593ef8433",
    # Shim before it refused a toolchain inside the project (PTC-221).
    "845e9721677c7e558b250494e8994537d9a526d6f90f7f84c233992594739d58",
    # Shim before the doctor and skills subcommands (PTC-217, PTC-218).
    "06e35aa39cf39e63486edf24ae0cdebb36f50af9534c146d6f453f6895fdc732",
    # Shim before it could run in place as the toolchain checkout's own launcher (PTC-214).
    "d09dd4abb03946afcd8df8735c01283003413aabfeed09b0e24f675681007efa",
    # Shim before the mcp and cli subcommands returned (PTC-199).
    "8ce63ed6b77567cf6d17243e43514cabab03d26f1a12fceb9bd155d5d40e8785",
    # PTC-48 shim (before the worktree fallback), as committed.
    "2a69b70be40af7382b24b451c05abe82ba00096b90d6f0e051729a75e35f365f",
    # PTC-48 shim after shfmt split its one-line blocks.
    "1b2b3c433ab51abfaeb4e6afeda571760aa1b02b03af7cdd05183eafaa245941",
    # Shim before PTC-54 (PTC-47 worktree fallback), as committed.
    "410a38ee600ce6bd5ecbdf957147d2ff8a2cc8c227764959b3fb2b8bd6dff39e",
    # PTC-54 shim before VIRTUAL_ENV clearing; also the shfmt form of the one above.
    "ad0dc15b4bf4313753e81087f9a9b0213e42e71624b87e26773c7106a1c9002d",
    # Shim before PTC-76 PLANE_TOOLCHAIN quote stripping.
    "c9988cb07cc0aa7ef1f64a7e51fa51d03fc8d1b11bdab908588b86792a597eaf",
    # Shim before values moved from .plane/ to config/.
    "bd2e746a754eb1a714b48135e8762dac31944cbe377a5ee781f24ebaf29b3eb6",
    # Shim before the prompt subcommand (PTC-126).
    "3a8d45936fdf925b083c0d6ca38830f967e44c096fb56cee93435a1ecfccbc4a",
    # Shim before the mcp subcommand was removed (Plane Cloud OAuth, PTC-75).
    "7c875112fca2ff9df21d9b61689d338b3c4e044f91cd65de76d4465cf295b996",
}

SETTING_NAMES = ("PLANE_MCP_URL", "PLANE_WORKSPACE", "PLANE_PROJECT")

# Installs before the move kept the values in .plane/ behind this file; revert still removes it.
GITIGNORE = (
    "# Local Plane values, secrets and switch state; never commit them.\n"
    "local.env\n*.enc.env\nenable-backup.json\n.plane-*\n.backup-*\n"
)

# Appended to config/.gitignore, where the values, the encrypted key and the switch baseline live.
CONFIG_IGNORE = (
    "# plane-toolchain:begin\n"
    "# Local Plane values, secrets and switch state; never commit them.\n"
    "local.env\n*.enc.env\nenable-backup.json\n.plane-*\n.backup-*\n"
    "# plane-toolchain:end\n"
)

# Ignored files the installer never creates but leaves behind on revert.
LOCAL_FILES = ("local.env", "plane.enc.env", "enable-backup.json")

# The local stdio facade, started by the shim; it reads PLANE_API_KEY from the environment.
MCP_ENTRY = {"command": "bash", "args": [".plane/plane.sh", "mcp"]}

# The hosted OAuth entry (PTC-75 to PTC-198); revert still recognises it.
HOSTED_MCP_ENTRY = {"type": "http", "url": "https://mcp.plane.so/http/mcp"}


def hook_group(command):
    return {"hooks": [{"type": "command", "command": command, "timeout": 5}]}


# Runs the nearest launcher from the current directory up to the top of the git checkout, so an
# installation in a subdirectory is found. It never looks above the checkout, where another user
# could have placed a file, and outside git it looks only in the current directory.
HOOK_GROUP = hook_group(
    'd="$(pwd -P)"; t="$(git rev-parse --show-toplevel 2>/dev/null)" || t="$d"; '
    'while [ ! -f "$d/.plane/plane.sh" ] && [ "$d" != "$t" ] && [ "$d" != / ]; '
    'do d="$(dirname "$d")"; done; '
    '[ ! -f "$d/.plane/plane.sh" ] || bash "$d/.plane/plane.sh" session'
)

# The hook up to v0.29.0, which looked only at the top of the checkout (PTC-436). Update replaces
# it and revert removes it.
KNOWN_HOOK_GROUPS = (
    hook_group(
        'f="$(git rev-parse --show-toplevel)/.plane/plane.sh"; [ ! -f "$f" ] || bash "$f" session'
    ),
)

LEGACY_CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    "# plane-toolchain:end\n"
)

# Codex passes only the variables named here to a stdio server.
CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    'env_vars = ["PLANE_API_KEY", "PLANE_TOOLCHAIN", "SOPS_AGE_KEY", "SOPS_AGE_KEY_FILE", "XDG_CONFIG_HOME"]\n'
    "# plane-toolchain:end\n"
)

# Grok Build reads project MCP servers from .grok/config.toml. No env block: the shim resolves the key.
GROK_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'command = "bash"\n'
    'args = [".plane/plane.sh", "mcp"]\n'
    "# plane-toolchain:end\n"
)

HOSTED_CODEX_BLOCK = (
    "# plane-toolchain:begin\n"
    "[mcp_servers.plane]\n"
    'url = "https://mcp.plane.so/http/mcp"\n'
    "# plane-toolchain:end\n"
)

# Must match the awaiting-decision label definition used in the toolchain's own project.
LABEL = {
    "name": "awaiting-decision",
    "color": "#EF4444",
    "description": "Agent is blocked until a human answers the question in the latest comment.",
}

# Directories the installer may create and, once empty, remove again (children before parents).
DIRECTORIES = (
    ".plane",
    ".plane/lib",
    "config",
    ".claude",
    ".codex",
    ".grok",
    ".agents",
    ".claude/skills",
    ".agents/skills",
    ".claude/skills/plane-tasks",
    ".agents/skills/plane-tasks",
    ".claude/skills/plane-tasks-selfhosted",
    ".agents/skills/plane-tasks-selfhosted",
)

# verbs.md released in v0.25.0, before comment show, comment update and the project tool (PTC-393, PTC-392), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "78bd309638eb46954a52df888350af49f58e24647ac477002f28573aaf27a914",
    "c0fa9c447b721228a442e4a0d3411165a4404b2febf7a41adc35419953cff620",
}

# config.md released in v0.27.0, before the project features and members verbs, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["config.md"] |= {
    "4e3fabca26e4b6bde878f8214adf4de15cbfb190a0f53d874e69a0119ac9888d",
    "1c40c99543e5b7f139a405433f83f53be89258f4378d39bb69ec1473370fd6b5",
}

# verbs.md released in v0.27.0, before the project features and members verbs, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "aad1840dde708b1af54017b4fefce2fd97a4a5758818764bd6f07638307117a6",
    "de7339dc98759bba80c8f35104f7e7893b54e72dd6c9e4a4a18d79adcd52a189",
}

# verbs.md released in v0.26.0, before the label_tasks verb, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "38d9f8a5579bd614a3ce6baa62e0cbb8e03fadda37223b6384122efa131d4ba0",
    "7c1f67a2f6f18aa2aebcb8b3a6a954fd8aa5d865eaeb9ce8676e65c4f7cffb56",
}

# lifecycle.md released unchanged in v0.23.0 to v0.25.0, before comment show and update (PTC-393).
KNOWN_SKILL_SECTION_SHA256["lifecycle.md"] |= {
    "37e7a8368a10277381a9732aeb05260079afb3cdfab118f0ef80ee2af6a0c3d7",
    "73b4476d9fdf1790e229c27e79a47f3c792b6f7b184262ee0ef35a7d9ddae914",
}

# removal.md released in v0.25.0, before the project tool (PTC-392), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["removal.md"] |= {
    "6e3e428521446824f7454750df155730da9139d5b27b583bbcabebff917c1529",
    "06942487f8a1871a1c5f33f06ce141120cc6c87fd4607a171dd3daefd192090c",
}

# removal.md released in v0.26.0 and v0.27.0, before task unarchive, task archived and module unarchive, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["removal.md"] |= {
    "8a3bd652b50d2611b769a47f494c72a65f11ff26afe5fdcaa1fde563288d8752",
    "9f84568e8beb6b6d7d393ada928af40977d1f5af8ccbfc0b9e1de98b14d7cca5",
}

# config.md released in v0.28.0, before the module unarchive verb, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["config.md"] |= {
    "0167319cebfac57a9268523f34314aa0cb3d11956a1e745459c7d4855c26e0db",
    "3ecddd96bef1cddd3a25429eeed32f54a468a851096488be39d9d722076510f5",
}

# maintenance.md released in v0.25.0 to v0.28.0, before the task types, history and pql reads, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["maintenance.md"] |= {
    "8f809b4234a86cba714875a86529cb61aaf08cef4a7d5a6c91b5affea3d59b28",
    "bf8d16037508736e71326de051387f9590029526f72bf228eccd896f443e3e09",
}

# maintenance.md released in v0.29.0 and v0.30.0, before the pql sentence lost its detail levels, LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["maintenance.md"] |= {
    "98aa88f0ba393dfeec8504787e65c39e7dee7bddf27f9aeb56c3105beabdd9f0",
    "b66f81239fae48f03ca6fe0067a1b195a866e34cee8d2ddf55a8cc10925b5c8d",
}

# verbs.md released in v0.28.0 and v0.29.0, before the conflict rule was corrected (PTC-410), LF and CRLF.
KNOWN_SKILL_SECTION_SHA256["verbs.md"] |= {
    "cf0e20bf5f93a9d0a97b929ff2db82a940063936b6256ddede3de55d223de195",
    "de0fbcfbf06874919cca16e398a9cff53d49d608995f7c71eac94183aba9c5c1",
}
