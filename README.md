![Elero Logo](elero.png) ![Home Assistant Logo](home_assistant_logo.png)

# Elero for Home Assistant

A [Home Assistant](https://www.home-assistant.io/) custom integration for the
[Elero](https://www.elero.com) Centero Transmitter Stick. It controls Elero radio
receivers such as venetian blinds, roller shutters, awnings, interior shading and
rolling doors.

- Set up in the Home Assistant UI, with automatic discovery of a plugged-in stick
- USB stick or a stick on another machine over the network (ser2net)
- Up, down, stop, intermediate position and ventilation / tilting position
- Several sticks, so more than 15 channels
- Automatic import of an existing YAML configuration from version 3.x

---

## Contents

- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Using the covers](#using-the-covers)
- [Limitations](#limitations)
- [Migration from version 3.x (YAML)](#migration-from-version-3x-yaml)
- [Remote transmitter with ser2net](#remote-transmitter-with-ser2net)
- [Issues and contribution](#issues-and-contribution)
- [Development](#development)
- [Contributors](#contributors)
- [Changelog](CHANGELOG.md)

---

## Prerequisites

- Home Assistant 2025.6 or newer.
- An Elero Centero Transmitter Stick. The stick is a 15-channel radio transmitter
  with two-way communication between the transmitter and the receivers.
- At least one receiver must be taught-in into the stick. The teach-in procedure is
  described in the *Centero Operation instruction* on
  [Elero's downloads page](https://www.elero.com/en/downloads-service/downloads/).

## Installation

### HACS

1. In HACS, open the menu (⋮) → *Custom repositories*.
2. Add `https://github.com/W00D00/home-assistant-elero` with the type *Integration*.
3. Search for *Elero Centero*, install it and restart Home Assistant.

### Manual

Copy the `custom_components/elero` folder into the `custom_components` folder of
your Home Assistant configuration directory and restart Home Assistant.

## Configuration

The integration is set up in the UI:
**Settings → Devices & services → Add integration → Elero**.
A plugged-in stick is also discovered automatically and offered on the integrations
page.

1. **Transmitter:** choose *USB / serial port* or *Network (ser2net)*.
   - USB: select the serial port. Prefer the `/dev/serial/by-id/...` path, because
     it does not change after a reboot. The serial number of the stick is detected
     automatically.
   - Network: enter `host:port` of the ser2net server and the serial number of the
     stick (see [Remote transmitter with ser2net](#remote-transmitter-with-ser2net)).
   - Optionally a cover is created for every channel that is taught to the stick.
2. **Covers:** open *Configure* on the transmitter entry and choose *Add cover*.
   Pick a channel (only taught, unused channels are offered), the type and the
   supported functions. *Change cover* and *Remove covers* are in the same menu.
3. **Elero groups (experimental):** in the same menu, *Add Elero group* combines two
   or more covers of the same transmitter into one entity that sends **one** radio
   telegram to all its channels. See [Limitations](#limitations) before you use it:
   with the tested stick only one cover of the group moves. A Home Assistant
   [cover group](https://www.home-assistant.io/integrations/group/) of the single
   covers works reliably instead.

The connection of a transmitter (serial port or ser2net address) can be changed
with *Reconfigure* on the transmitter entry. If a local stick moves to another port,
the integration finds it again by its serial number.

### Devices and entities

Every transmitter is a device, and each cover and group is a device of its own,
connected via the transmitter. A cover device has the cover entity and an
*Elero state* sensor, so Home Assistant shows them as *Living room* and
*Living room Elero state*. Rename a cover or group device, or give it an area, on
its device page.

Unique IDs are `<serial number>_<channel>` for covers (the same as in version 3.x),
`<serial number>_group_<group id>` for groups and
`<serial number>_<channel>_elero_state` for the state sensors.

## Using the covers

Cover types and their Home Assistant device classes:

| Elero type        | Device class |
| ----------------- | ------------ |
| Venetian blind    | `blind`      |
| Roller shutter    | `shutter`    |
| Awning            | `awning`     |
| Interior shading  | `shade`      |
| Rolling door      | `garage`     |

Supported functions you can enable per cover:

| Function            | Elero command                                                    |
| ------------------- | ---------------------------------------------------------------- |
| Up / Down / Stop    | up / down / stop                                                 |
| Set position        | slider: 0 down, 25 ventilation, 75 intermediate, 100 up          |
| Open tilt           | intermediate position                                            |
| Close tilt          | ventilation / tilting position                                   |
| Stop tilt           | stop                                                             |
| Set tilt position   | slider: up to 50 ventilation, above 50 intermediate              |

Elero receivers only know these fixed positions, so a position slider moves to the
closest one. The state of a cover is the standard Home Assistant cover state
(`open`, `closed`, `opening`, `closing`). The raw Elero state (e.g. top,
intermediate, ventilation, blocking, overheated) is shown by the *Elero state*
sensor of the cover (`sensor.<cover>_elero_state`) and is also in the
`elero_state` attribute of the cover.

The receivers of a transmitter are polled for their state one after another, every
60 seconds by default. After a command, or when a receiver reports that it is
moving (also when moved by a remote), it is polled every 2 seconds until it stops,
so the end position shows up within seconds.

The polling interval (15 seconds to 1 hour) is set with *Configure* →
*Polling interval* on the transmitter entry. The receivers do not report changes
on their own, so a cover moved with a remote shows up at the next poll. Every
poll is a radio telegram, and the Elero radio is designed for a few telegrams per
hour, so keep the interval long unless you need remote changes to show up faster.

Example automation that moves a cover into the intermediate position:

```yaml
automation:
  - alias: "Shade the living room in the afternoon"
    triggers:
      - trigger: time
        at: "14:00:00"
    actions:
      - action: cover.open_cover_tilt
        target:
          entity_id: cover.living_room
```

## Limitations

- **Group commands:** according to the documentation of the stick, one command can
  control several channels at once. In practice this does not work: tested
  directly on the serial port (29.11.2026), an Easy Send to channels 1 and 2
  (`aa054c000320e2`) moved only channel 2, also with four seconds of silence
  afterwards, and the stick sent no answer. A single-channel command is confirmed
  within 0.2 s. The radio protocol itself supports group telegrams, so the limit is
  the stick's firmware. Elero has not answered my question about this. That is why
  Elero groups are experimental and their commands are sent once without waiting
  for an answer.
- **Channel 16** of the stick is not used, because it does not work reliably.

## Migration from version 3.x (YAML)

An existing YAML configuration (`elero:` and `cover:` entries with
`platform: elero`) is imported automatically on the first start of version 4.0.0:

- one config entry per transmitter, local sticks are matched by serial number,
- one cover per configured channel with its name, type and supported functions,
- existing entities are taken over: as the unique IDs stay the same, entity IDs,
  custom names, areas and the history are kept.

The YAML is imported once per transmitter. If a transmitter has already been set up
in the UI, only channels that are not configured yet are added, so changes made in
the UI are not overwritten. Afterwards the YAML is ignored: covers you delete in the
UI do not come back, and changes to the YAML have no effect.

A repair issue reminds you to remove the YAML afterwards. If parts of the YAML could
not be imported (for example because the stick was not plugged in or a cover
references an unknown transmitter), a repair issue lists them instead. Fix the
problem and restart Home Assistant, or add the missing parts in the UI, before you
remove the YAML.

Changes compared to version 3.x:

- The former extra states `intermediate`, `stopped`, `ventilation/tilt` and
  `undefined` are no longer used as entity state; the raw Elero state is still in
  the `elero_state` attribute.
- The device classes are more specific (see [Using the covers](#using-the-covers));
  before, everything except rolling doors was `window`.
- The `ELERO_DEVICE` / `ELERO_SERIAL_NUMBER` environment variables are no longer
  read; select the port in the UI instead.

Pre-release builds of 4.0.0 stored covers and groups as config subentries with a
device per cover. They are migrated automatically: covers and groups move to the
options, and the name and area given to a cover device are kept.

Version 4.0.0 put all covers and groups on the transmitter device, so their names
started with *Elero*. From 4.1.0 on every cover and group has its own device again.
Entity IDs stay the same; a name or area given to a cover entity moves to its new
device.

<details>
<summary>The YAML format that is imported</summary>

```yaml
elero:
  transmitters:
    - serial_number: A1234567
      device_path: /dev/serial/by-id/usb-elero_GmbH_Transmitter_Stick_A1234567-if00-port0  # optional
      baudrate: 38400  # optional, these are the defaults
      bytesize: 8
      parity: "N"
      stopbits: 1
  remote_transmitters:
    - serial_number: B7654321
      address: "192.168.1.10:20109"

cover:
  - platform: elero
    covers:
      bathroom:
        serial_number: A1234567
        name: Bathroom
        channel: 1
        device_class: roller shutter  # venetian blind, roller shutter, awning, interior shading, rolling door
        supported_features:  # up, down, stop, set_position, open_tilt, close_tilt, stop_tilt, set_tilt_position
          - up
          - down
          - stop
```

The full 3.x documentation is in the
[v3.4 README](https://github.com/W00D00/home-assistant-elero/blob/v3.4/README.md).

</details>

## Remote transmitter with ser2net

The stick can be plugged into another machine, for example a Raspberry Pi, and
reached over the network with [ser2net](https://github.com/cminyard/ser2net).

Install ser2net (version 4 uses a YAML configuration):

```bash
sudo apt-get install ser2net
```

Find the ID of the stick:

```bash
ls /dev/serial/by-id
```

Add a connection to `/etc/ser2net.yaml`, with the ID of your stick:

```yaml
connection: &elero
  accepter: tcp,20109
  enable: on
  connector: serialdev,/dev/serial/by-id/usb-elero_GmbH_Transmitter_Stick_AU00JHUU-if00-port0,38400n81,local
  options:
    kickolduser: true
```

Then add the transmitter in Home Assistant with *Network (ser2net)*, the address
`<ip of the Raspberry Pi>:20109` and the serial number of the stick (the part after
`Transmitter_Stick_` in the ID, `AU00JHUU` in the example).

**ser2net does not start after a reboot:** sometimes the stick is not ready when
ser2net starts, and `sudo service ser2net status` shows *Invalid name/port*. A
restart of the service fixes it. To do this automatically 30 seconds after every
boot, run `sudo crontab -e` and add:

```
@reboot /usr/bin/sleep 30 && /usr/sbin/service ser2net restart
```

Helpful commands: `ss -tulw` shows the open ports, and this script shows the
details of the connected USB serial devices:

```python
from serial.tools import list_ports

for port in list_ports.comports():
    print(port.device, port.serial_number, port.manufacturer, port.product)
```

## Issues and contribution

Please report problems and feature requests in the
[GitHub issues](https://github.com/W00D00/home-assistant-elero/issues). Add the
debug log of the integration if you can (*Settings → Devices & services → Elero →
Enable debug logging*).

Pull requests are welcome. For a larger change, please open an issue first so we can
discuss it. Keep a pull request to one topic, and squash "fix typo" style commits.

## Development

The tests are not part of the integration (`custom_components/elero`) and are not
installed into Home Assistant. They use
[pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)
and an emulated Transmitter Stick:

```bash
uv venv --python 3.14
uv pip install pytest-homeassistant-custom-component pyserial ruff
.venv/bin/ruff format --check . && .venv/bin/ruff check .
.venv/bin/pytest
```

## Contributors

Thanks to everyone who has contributed to this integration:

- [W00D00](https://github.com/W00D00) (István Szirtes): author and maintainer
- [r00tat](https://github.com/r00tat): UI configuration, one device per transmitter
  and YAML import (version 4.0.0), hassfest and HACS fixes
- [dfigus](https://github.com/dfigus): Home Assistant compatibility fixes, HACS
  folder layout
- [matrixx567](https://github.com/matrixx567): remote transmitter with ser2net,
  Home Assistant 2023.5 fix
- [caco3](https://github.com/caco3): README improvements
- [deimosfr](https://github.com/deimosfr): device path support
- [tinkerdudeno1](https://github.com/tinkerdudeno1): transmitter configuration via
  environment variables
- [frenck](https://github.com/frenck): brand assets
- [markoberholzer-es](https://github.com/markoberholzer-es) (Mark Oberholzer):
  [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async),
  the source of the fast polling while a cover moves, of one polling cycle per
  transmitter and of the French translation
- [BayerSe](https://github.com/BayerSe): longer polling interval
