<div align="center">

<img src="https://raw.githubusercontent.com/bukta-attila/ha-yoosee/main/images/header.png" alt="Yoosee" width="420">

[![HACS Default](https://img.shields.io/badge/HACS-DEFAULT-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white&labelColor=555555)](https://github.com/hacs/default)
[![Home Assistant Custom Integration](https://img.shields.io/badge/HOME%20ASSISTANT-CUSTOM%20INTEGRATION-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white&labelColor=555555)](https://www.home-assistant.io/)
[![Latest release](https://img.shields.io/github/v/release/bukta-attila/ha-yoosee?style=for-the-badge&logo=github&logoColor=white&label=RELEASE&labelColor=555555&color=22C55E)](https://github.com/bukta-attila/ha-yoosee/releases)
</div>

Unofficial Home Assistant integration for Yoosee / Gwell cameras. Not affiliated with Yoosee or Gwell.

<p align="center"><img src="https://raw.githubusercontent.com/bukta-attila/ha-yoosee/main/images/demo.gif" alt="Live view and SD card playback" width="640"></p>

## Features

- Live view with audio, over the local network or the cloud
- SD card playback on a 24-hour timeline
- Save recordings as MP4
- Sidebar panel

## Supported cameras

| | 8-digit ID | 10-digit ID |
|---|---|---|
| Live view | yes | yes |
| Playback | yes | yes |
| Save as MP4 | yes | yes |

Planned: PTZ, two-way audio, motion alerts.

## Install

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bukta-attila&repository=ha-yoosee&category=integration)

Settings, Marketplace, Yoosee, then restart Home Assistant. Before 2026.11 use HACS.

Manual: copy `custom_components/yoosee_cloud` into `config/custom_components` and restart.

## Setup

Settings, Devices and Services, Add Integration, Yoosee. Sign in with your Yoosee e-mail and pick the cameras.

Local live view (RTSP): if you set a password under NVR Connection in the Yoosee app, enter the same one in Home Assistant. Settings, Devices and Services, Yoosee, **Camera settings** of the camera, **RTSP password**. Without it the live view falls back to the cloud.

## Report a problem

Settings, Devices and Services, Yoosee, three-dot menu of the account, **Download diagnostics**. Attach the file to an [issue](https://github.com/bukta-attila/ha-yoosee/issues). Passwords, camera IDs, names and IP addresses are removed.

## Websocket API

`yoosee_cloud/days`, `recordings`, `clip`, `export`, `export_status`, `export_delete`.
