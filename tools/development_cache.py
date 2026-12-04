# SPDX-License-Identifier: Apache-2.0
"""Find the last published development image to reuse as build cache (#203).

Each release builds on a fresh runner, so without a cache source every tool layer is rebuilt
with new timestamps and logs and gets a new digest. Building with `cache_from` the previous
release's image keeps unchanged tool layers byte for byte, so a consumer pulls only the
library layer. Only an image that carries inline cache metadata can serve, and the 2.7.x
images do not, so this finds nothing until the first image built with `BUILDKIT_INLINE_CACHE`
is published.

Finding nothing is normal and never an error: the build then runs without a cache source.
Every failure to read the registry, of any kind, is treated the same way, and the tag listing
stops after a bounded number of pages, so a registry outage or a malformed reply can neither
fail nor hang a release.
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request

REGISTRY = "ghcr.io"
REPOSITORY = "living-proof-labs/livingproof"
TAG = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)-development-(amd64|arm64)$")
INLINE_CACHE_KEY = "moby.buildkit.cache.v0"
MANIFESTS = ", ".join(
    [
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
TIMEOUT_SECONDS = 20
CANDIDATES = 5  # Newest images to inspect; older ones are not worth more registry reads.
MAX_PAGES = 20  # Tag list pages to follow; GHCR returns all tags on one page today.


def request(url, accept="application/json", token=None, opener=urllib.request.urlopen):
    headers = {"Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with opener(urllib.request.Request(url, headers=headers), timeout=TIMEOUT_SECONDS) as response:
        return response.read(), dict(response.headers)


def anonymous_token(opener=urllib.request.urlopen):
    scope = urllib.parse.quote(f"repository:{REPOSITORY}:pull")
    body, _ = request(f"https://{REGISTRY}/token?service={REGISTRY}&scope={scope}", opener=opener)
    return json.loads(body)["token"]


def development_tags(arch, get):
    """Every `<version>-development-<arch>` tag, newest version first."""
    found, seen = [], set()
    url = f"https://{REGISTRY}/v2/{REPOSITORY}/tags/list?n=1000"
    while url:
        if url in seen or len(seen) >= MAX_PAGES:
            raise ValueError(f"tag list did not end after {len(seen)} pages")
        seen.add(url)
        body, headers = get(url)
        listing = json.loads(body)
        if not isinstance(listing, dict):
            raise ValueError(f"tag list is not a JSON object: {type(listing).__name__}")
        for tag in listing.get("tags") or []:
            match = TAG.fullmatch(tag)
            if match and match[4] == arch:
                found.append((tuple(int(part) for part in match.groups()[:3]), tag))
        link = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link", ""))
        url = urllib.parse.urljoin(url, link[1]) if link else None
    return [tag for _, tag in sorted(found, reverse=True)]


def has_inline_cache(tag, get):
    base = f"https://{REGISTRY}/v2/{REPOSITORY}"
    manifest, _ = get(f"{base}/manifests/{tag}", MANIFESTS)
    digest = json.loads(manifest)["config"]["digest"]
    config, _ = get(f"{base}/blobs/{digest}")
    config = json.loads(config)
    return isinstance(config, dict) and INLINE_CACHE_KEY in config


def resolve(arch, current_version="", get=None):
    """The reference of the newest earlier development image usable as cache, or None."""
    try:
        if get is None:
            token = anonymous_token()
            get = lambda url, accept="application/json": request(url, accept, token)  # noqa: E731
        tags = development_tags(arch, get)
    except Exception as error:  # Any failure means no cache source, never a failed build.
        print(f"development-cache: no cache source ({error!r})", file=sys.stderr)
        return None
    for tag in [t for t in tags if t != f"{current_version}-development-{arch}"][:CANDIDATES]:
        try:
            if has_inline_cache(tag, get):
                return f"{REGISTRY}/{REPOSITORY}:{tag}"
        except Exception as error:  # One unreadable image only skips that candidate.
            print(f"development-cache: skipping {tag} ({error!r})", file=sys.stderr)
    return None


def main(argv):
    arch, current = argv[0], (argv[1] if len(argv) > 1 else "")
    reference = resolve(arch, current)
    if reference is None:
        print("development-cache: building without a cache source")
        return ""
    print(f"development-cache: using {reference} as the cache source")
    return reference


def export(reference, env_file):
    """Hand the cache source to later workflow steps, which docker/with-build-cache.sh reads."""
    if reference and env_file:
        with open(env_file, "a") as stream:
            stream.write(f"LIVINGPROOF_DEVELOPMENT_CACHE_FROM={reference}\n")


if __name__ == "__main__":
    export(main(sys.argv[1:]), os.environ.get("GITHUB_ENV"))
