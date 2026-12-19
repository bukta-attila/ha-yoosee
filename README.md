<div align="center">

<img src="https://raw.githubusercontent.com/bukta-attila/ha-yoosee/main/images/header.png" alt="Yoosee" width="420">

[![HACS Default](https://img.shields.io/badge/HACS-DEFAULT-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white&labelColor=555555)](https://github.com/hacs/default)
[![Home Assistant Custom Integration](https://img.shields.io/badge/HOME%20ASSISTANT-CUSTOM%20INTEGRATION-41BDF5?style=for-the-badge&logo=home-assistant&logoColor=white&labelColor=555555)](https://www.home-assistant.io/)
[![Latest release](https://img.shields.io/github/v/release/bukta-attila/ha-yoosee?style=for-the-badge&logo=github&logoColor=white&label=RELEASE&labelColor=555555&color=22C55E)](https://github.com/bukta-attila/ha-yoosee/releases)
</div>

Unofficial Home Assistant integration for Yoosee / Gwell cameras. Not affiliated with, authorized, or endorsed by Yoosee or Gwell. Use at your own risk.

It speaks the same cloud and local protocols as the Yoosee mobile app, so you do not need to set up RTSP or ONVIF separately.

<p align="center"><img src="https://raw.githubusercontent.com/bukta-attila/ha-yoosee/main/images/demo.gif" alt="Live view and SD card playback" width="640"></p>

## Features

- Live view (snapshot, HLS, WebRTC) with audio
- SD card playback with a draggable 24-hour timeline
- Save up to 30 minutes of a recording as MP4
- One account, each camera as its own device and sub-entry
- Local RTSP when the camera is reachable on the LAN, cloud otherwise
- Sidebar panel for live view, playback and clips
- Experimental: live view for newer cameras with an ID above 4294967296, H.264 only, no playback yet

## Planned

- PTZ control
- Two-way audio
- Motion alerts

## Contributing

Contributions are welcome. If anything is missing or broken, open an [issue](https://github.com/bukta-attila/ha-yoosee/issues) and let me know what happened.

## Install

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bukta-attila&repository=ha-yoosee&category=integration)

1. Settings, Marketplace, search for Yoosee.
2. Install it, then restart Home Assistant.

Before Home Assistant 2026.11, install Yoosee from HACS the same way.

### Manual

Copy `custom_components/yoosee_cloud` into your `config/custom_components` folder and restart Home Assistant.

## Setup

1. Settings, Devices and Services, Add Integration, Yoosee.
2. Enter your Yoosee account email, password, and region.
3. Pick the cameras to add.

Each camera is a sub-entry with its own settings (gear icon): live source (automatic, local only, cloud only), an optional RTSP password, and an optional external live-view entity. Factory app keys ship with the integration and can be overridden in the account options.

## Troubleshooting

1. Repeat what failed, for example open the camera in the Yoosee panel.
2. Open Settings, Devices and Services, Yoosee. Open the three-dot menu of the account and choose **Download diagnostics**.
3. Attach the file to an [issue](https://github.com/bukta-attila/ha-yoosee/issues).

The file holds the state of your cameras and the latest events of this integration since Home Assistant started, including the panel in your browser. Passwords, tokens, camera IDs, names and IP addresses are removed. Home Assistant adds its own system details and the list of your custom integrations.

## Without the sidebar panel

The panel is optional. Live view works through each camera's `camera.*` entity in any Lovelace card. Playback is available over the websocket API with the `yoosee_cloud/days`, `yoosee_cloud/recordings`, and `yoosee_cloud/clip` commands, which return a signed, playable stream URL per segment. Clips are saved with `yoosee_cloud/export`, `yoosee_cloud/export_status` (a signed download URL once done), and `yoosee_cloud/export_delete`.
