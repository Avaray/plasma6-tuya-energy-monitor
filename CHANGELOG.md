# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- The popup live chart now defaults to 64 bars instead of 12
  (existing saved choices are unchanged).

- New chart-scale option "Use highest recorded power as the 100%
  scale": the backend persistently tracks the highest live power
  reading ever recorded and the tray/popup bars scale against it
  (the fixed watts scale is disabled while it is on). A refresh-icon
  button in settings resets the recorded peak.

- Day summary in the history view now also shows the maximum hourly
  consumption next to the average (e.g. "Avg/hour: 0.29 kWh · Max: 0.62 kWh (14:00)").
- For the current day, future hours are not counted as missing and peak
  ties resolve to the most recent hour, so today's maximum is shown
  correctly instead of the first tied hour after midnight.
- Today's average and maximum live power (W) are tracked by the backend
  from poller readings and shown in the popup header next to the current
  power and in the tray tooltip.
