# Bridge-network overlay on the old-environment image autoware_internal:2026
# (Autoware v0.41.2 fork dtanony/autoware0412, the same build as the host's ~/autoware).
#
# The `legacy` profile ran this image with network_mode=host and privileged, which put
# ROS 2 / Cyclone DDS traffic on the campus LAN (storm-control reported by the network administrator).
# This overlay only adds what the bridge worker needs and pins DDS to loopback;
# Autoware, AWSIM and the scenario code inside the base image are not changed.
#
# Build (context = docker/):
#   docker build -f docker/autoware_0412_bridge.Dockerfile -t autoware_internal:2026-0412-bridge docker
ARG AUTOWARE_BASE_IMAGE=autoware_internal:2026
FROM ${AUTOWARE_BASE_IMAGE}

ARG AUTOWARE_BASE_IMAGE
ARG DEBIAN_FRONTEND=noninteractive

USER root
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# The bridge worker starts its own Xvfb (the legacy profile apt-installed it at every start).
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb x11-utils \
    && rm -rf /var/lib/apt/lists/*

# Keep DDS on loopback even when the profile's cyclonedds.xml mount is missing.
# The base image's own /home/passd/cyclonedds.xml is replaced by the loopback-only one.
ENV RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
ENV CYCLONEDDS_URI=/home/passd/cyclonedds.xml
COPY cyclonedds_awsim.xml /home/passd/cyclonedds.xml
RUN chown 1000:1000 /home/passd/cyclonedds.xml

LABEL org.awsim_launch.base_image="${AUTOWARE_BASE_IMAGE}" \
      org.awsim_launch.autoware="dtanony/autoware0412 (Autoware universe v0.41.2) 6784dc9" \
      org.awsim_launch.purpose="E3c host-versus-container comparison on a bridge network"
