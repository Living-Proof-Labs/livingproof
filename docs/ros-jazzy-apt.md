# ROS 2 Jazzy apt source

The Ubuntu Noble development image carries the public
[Cloudsmith ROS Jazzy repository](https://cloudsmith.io/~living-proof-labs/repos/ros-jazzy/)
after disabling the upstream `packages.ros.org` source. It is limited to ROS 2
Jazzy binary packages for `amd64` and `arm64`, and is disabled by default so
ordinary image builds and apt updates do not add another live dependency. To
experiment with it in the development image, run:

```sh
sudo sed -i 's/^Enabled: no/Enabled: yes/' \
  /etc/apt/sources.list.d/livingproof-ros-jazzy.sources
sudo apt-get update
```

The Debian-based runtime image carries the same source declaration and dedicated
keyring, but leaves the source disabled because Ubuntu Noble packages must not be
installed into the Debian runtime. The runtime remains offline at execution time;
the declaration is available for a future Ubuntu-based runtime or an explicit
compatible installation.

This is a cache demonstration, not a production rollout. It covers ROS 2 Jazzy
only and does not replace or repair Gazebo's separate OSRF feed. Cloudsmith
upstream validation and retention after removal are not asserted here.

The image build fetches the repository's ASCII-armored public key over HTTPS into
a dedicated `Signed-By` keyring. The verified key fingerprint is
`32B4068A26E6D30FB359D9A9217CDA1BD5802119`; the key is never installed in
apt's global trust store.
