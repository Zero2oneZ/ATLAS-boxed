"""rewriter — depth-tracking HTML rewriter that attaches/removes the CL layer.

Design notes:
  * convert_charrefs=False so entities round-trip byte-faithfully. The stock
    HTMLParser default rewrites &amp; -> & and corrupts captured pages.
  * Void elements never push depth and never emit a close tag.
  * Idempotent: existing data-cl-* attributes are dropped before re-injecting,
    and any <script> carrying the injection marker is skipped on re-write.
  * strip_only=True turns the same pass into an uninstaller.
"""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser

from .roles import color_for, infer_role

MARKER = "atlas:dom_inject"

# Signatures of the pre-generalization payload emitted by bin/atlas_manifest_html.
# Those scripts carry no marker attribute, so they are matched on content.
LEGACY_SIGNATURES = (
    "atlas-manifest-container",
    "window.atlasManifest",
    "[ATLAS MANIFEST]",
)

VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}

# Tag sets selectable from the CLI.
TAG_SETS = {
    "div": {"div"},
    "block": {"div", "section", "article", "aside", "header", "footer", "nav",
              "main", "form", "table", "ul", "ol", "figure"},
    "interactive": {"a", "button", "input", "select", "textarea", "form", "label"},
    "all": None,  # every element
}


class CLRewriter(HTMLParser):
    """Walk the document, maintain element depth, rewrite matched open tags."""

    def __init__(self, tags: set[str] | None = None, strip_only: bool = False,
                 skip_hidden_tags: bool = True):
        super().__init__(convert_charrefs=False)
        self.tags = tags
        self.strip_only = strip_only
        self.skip_hidden_tags = skip_hidden_tags

        self.out: list[str] = []
        self.depth = 0
        self.max_depth = 0
        self.nodes: list[dict] = []
        self.modified = 0
        self.stripped = 0
        self._open: list[str] = []
        self._drop_script_depth = 0  # >0 while inside a marker-tagged injected script
        self._script_idx: list[int] = []  # output offsets of open <script> tags

    # -- helpers ---------------------------------------------------------
    def _w(self, s: str) -> None:
        if self._drop_script_depth == 0:
            self.out.append(s)

    def _matches(self, tag: str) -> bool:
        if self.strip_only:
            return False
        return self.tags is None or tag in self.tags

    @staticmethod
    def _esc_attr(v: str) -> str:
        """Re-escape an attribute value.

        HTMLParser always resolves entity references inside attribute values,
        even with convert_charrefs=False. Escaping only quotes would emit a raw
        `<` or `&` back into the attribute and corrupt payloads such as
        data-replace-button-html. Order matters: `&` first.
        """
        return (str(v).replace("&", "&amp;")
                      .replace("<", "&lt;")
                      .replace(">", "&gt;")
                      .replace('"', "&quot;"))

    @classmethod
    def _render(cls, tag: str, attrs: dict, self_closing: bool = False) -> str:
        parts = [f"<{tag}"]
        for k, v in attrs.items():
            if v is None:
                parts.append(f" {k}")
            else:
                parts.append(f' {k}="{cls._esc_attr(v)}"')
        parts.append("/>" if self_closing else ">")
        return "".join(parts)

    def _decorate(self, tag: str, attrs: dict) -> dict:
        """Remove any prior CL attrs, then attach fresh ones if this tag matches."""
        had_cl = any(k.startswith("data-cl") for k in attrs)
        attrs = {k: v for k, v in attrs.items() if not k.startswith("data-cl")}
        if had_cl:
            self.stripped += 1

        if not self._matches(tag):
            return attrs

        role = infer_role(tag, attrs, self.depth)
        color = color_for(role)
        z = self.depth * 12
        seed = f"{tag}|{attrs.get('id','')}|{attrs.get('class','')}|{self.depth}|{len(self.nodes)}"
        cid = hashlib.sha256(seed.encode()).hexdigest()[:12]

        attrs["data-cl"] = "manifest"
        attrs["data-cl-tag"] = tag
        attrs["data-cl-role"] = role
        attrs["data-cl-z"] = str(z)
        attrs["data-cl-color"] = color
        attrs["data-cl-depth"] = str(self.depth)
        attrs["data-cl-cid"] = cid

        self.modified += 1
        self.nodes.append({
            "cid": cid,
            "tag": tag,
            "role": role,
            "depth": self.depth,
            "z": z,
            "color": color,
            "id": attrs.get("id", ""),
            "class": attrs.get("class", ""),
        })
        return attrs

    # -- HTMLParser callbacks -------------------------------------------
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        adict = dict(attrs)

        # Drop a previously injected payload script entirely.
        if tag == "script" and MARKER in str(adict.get("data-atlas") or ""):
            self._drop_script_depth += 1
            self.stripped += 1
            return

        if tag == "script":
            self._script_idx.append(len(self.out))

        if tag not in VOID:
            self.depth += 1
            self.max_depth = max(self.max_depth, self.depth)
            self._open.append(tag)

        adict = self._decorate(tag, adict)
        self._w(self._render(tag, adict))

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        adict = dict(attrs)
        self.depth += 1
        self.max_depth = max(self.max_depth, self.depth)
        adict = self._decorate(tag, adict)
        self.depth -= 1
        self._w(self._render(tag, adict, self_closing=True))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script":
            if self._drop_script_depth > 0:
                self._drop_script_depth -= 1
                return
            if self._script_idx:
                idx = self._script_idx.pop()
                body = "".join(self.out[idx:])
                if any(sig in body for sig in LEGACY_SIGNATURES):
                    # Legacy atlas_manifest_html payload — drop it wholesale.
                    del self.out[idx:]
                    self.stripped += 1
                    if self._open and self._open[-1] == "script":
                        self._open.pop()
                        self.depth = max(0, self.depth - 1)
                    return
        if tag in VOID:
            self._w(f"</{tag}>")
            return
        if tag in self._open:
            # Unwind to the matched tag so malformed markup cannot drift depth.
            while self._open:
                popped = self._open.pop()
                self.depth = max(0, self.depth - 1)
                if popped == tag:
                    break
        self._w(f"</{tag}>")

    # Fidelity passthroughs
    def handle_data(self, data):
        self._w(data)

    def handle_entityref(self, name):
        self._w(f"&{name};")

    def handle_charref(self, name):
        self._w(f"&#{name};")

    def handle_comment(self, data):
        if MARKER in data:
            self.stripped += 1
            return
        self._w(f"<!--{data}-->")

    def handle_decl(self, decl):
        self._w(f"<!{decl}>")

    def handle_pi(self, data):
        self._w(f"<?{data}>")

    def unknown_decl(self, data):
        self._w(f"<![{data}]>")

    @property
    def html(self) -> str:
        return "".join(self.out)
