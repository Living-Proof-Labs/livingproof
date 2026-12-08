<!-- SPDX-License-Identifier: Apache-2.0 -->
# ROS 2 Jazzy apt cache demonstration

Both images carry the public Cloudsmith ROS 2 Jazzy source declaration and its
repository-scoped public key (fingerprint `32B4068A26E6D30FB359D9A9217CDA1BD5802119`).
The source is disabled by default. No image build, ordinary apt update, or
runtime command needs to contact Cloudsmith. Do not enable the Noble source on
the Debian Bookworm runtime.

## Test anonymously in the Noble development image

Use a disposable candidate development container as root. Keep the inherited
`packages.ros.org` source disabled. This check uses only Cloudsmith, fresh APT
lists, and no preexisting package status. It downloads but does not install:

```bash
set -euo pipefail
work=$(mktemp -d)
cd "$work"
mkdir -p lists/partial
touch status
sed 's/^Enabled: no$/Enabled: yes/' \
  /etc/apt/sources.list.d/livingproof-ros-jazzy.sources > ros-jazzy.sources
opts=(-o "Dir::Etc::sourcelist=$work/ros-jazzy.sources"
      -o Dir::Etc::sourceparts=- -o "Dir::State::lists=$work/lists"
      -o "Dir::State::status=$work/status" -o "APT::Sandbox::User=root")
case "$(dpkg --print-architecture)" in
  amd64)
    version=0.26.11-1noble.20261105.125916
    sha=856b4ca37749e306e52cf0b22944a89a4eee158d98fecfaec667fc73b44f14ec ;;
  arm64)
    version=0.26.11-1noble.20261106.020513
    sha=d14912ebcf991b32234d1bff89b41ada421d1118020f4fa48699edf89bb45ec6 ;;
  *) exit 1 ;;
esac
package=ros-jazzy-rosbag2-storage-mcap
apt-get "${opts[@]}" update --error-on=any
apt-cache "${opts[@]}" policy "$package"
apt-get "${opts[@]}" download "$package=$version"
printf '%s  %s\n' "$sha" ./*.deb | sha256sum -c -
```

If the cache cannot supply that exact version, the check fails rather than
falling back to a live ROS source. This is a cache demonstration, not a
production rollout. It covers ROS 2 Jazzy only, not Gazebo's separate OSRF feed.
Cache retention and Cloudsmith's upstream validation settings are unverified.
