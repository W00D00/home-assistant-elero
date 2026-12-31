![Elero Logo](elero.png) ![Home Assistant Logo](home_assistant_logo.png)

# Elero for Home Assistant

A [Home Assistant](https://www.home-assistant.io/) custom integration for the
[Elero](https://www.elero.com) Centero Transmitter Stick. It controls Elero radio
receivers such as venetian blinds, roller shutters, awnings, interior shading and
rolling doors.

- Set up in the Home Assistant UI, with automatic discovery of a plugged-in stick
- USB stick or a stick on another machine over the network (ser2net)
- Up, down, stop, intermediate position and ventilation / tilting position
- Optional position in percent from the travel time of a cover, so any position
  can be set; the travel times are learned from full runs, no stopwatch needed
  ([Position from travel time](#position-from-travel-time))
- A state sensor per cover with the raw Elero state (e.g. blocked, overheated)
- Optional buttons per cover for the ventilation and intermediate positions, for
  dashboards and voice assistants ([Position buttons](#position-buttons))
- Experimental: Elero switching and dimming receivers as lights ([Lights](#lights-experimental))
- Fast state updates while a cover moves
- Diagnostics download for bug reports ([Diagnostics](#diagnostics))
- Several sticks, so more than 15 channels
- Automatic import of an existing YAML configuration from version 3.x
- English, German, French and Hungarian texts; more languages are easy to add ([Translations](#translations))

---

## Contents

- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Devices and entities](#devices-and-entities)
- [Controlling a cover](#controlling-a-cover)
- [Lights (experimental)](#lights-experimental)
- [FAQ](#faq)
- [Limitations](#limitations)
- [Migration from version 3.x (YAML)](#migration-from-version-3x-yaml)
- [Remote transmitter with ser2net](#remote-transmitter-with-ser2net)
- [Issues and contribution](#issues-and-contribution)
- [Translations](#translations)
- [Development](#development)
- [Contributors](#contributors)
- [Changelog](CHANGELOG.md)

---

## Prerequisites

- Home Assistant 2025.10 or newer.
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

Everything is set up in the Home Assistant UI, no YAML is needed. This chapter
goes through every screen and option. For a quick start: add the transmitter (1),
create the covers (2), and you are done; the rest is optional.

### 1. Add the transmitter stick

Open **Settings → Devices & services → Add integration → Elero** and choose how
the stick is connected:

- **USB / serial port** (stick plugged into the Home Assistant machine):
  - *Serial port*: pick the port from the list. Prefer the
    `/dev/serial/by-id/...` path, because it does not change after a reboot or
    when you plug in other USB devices. Elero sticks are listed first.
  - *Serial number*: leave it empty, it is read from the stick. Fill it in only if
    the form asks for it (the stick could not be detected automatically).
- **Network (ser2net)** (stick plugged into another machine, see
  [Remote transmitter with ser2net](#remote-transmitter-with-ser2net)):
  - *Address*: `host:port` of the ser2net server, e.g. `192.168.1.10:20109`.
  - *Serial number*: the serial number of the stick (the part after
    `Transmitter_Stick_` in its `/dev/serial/by-id` name). It identifies the stick,
    so it must be correct.
- **Create a cover for every taught channel** (on by default): when the connection
  test succeeds, a cover is created for every channel that is taught to the stick.
  They are named *Channel 1*, *Channel 2*, ..., typed as roller shutters with
  up, down and stop. Rename and change them afterwards (see below). Switch it off
  to add the covers one by one yourself.

Before the entry is created, the integration connects to the stick and reads its
taught channels. If that fails, the form shows *Failed to connect to the
transmitter stick*: check the port or address and that no other program (or a
second ser2net client) uses the stick.

**Automatic discovery:** a plugged-in stick (USB ID `0403:6001`, manufacturer
*elero*) is discovered automatically. Home Assistant then shows *Elero
Transmitter Stick found* on the integrations page; confirm it to set it up.

Every stick can be added only once (it is identified by its serial number). With
several sticks you get more than 15 channels: add each stick as its own
transmitter.

### 2. Covers

A cover is one Elero receiver (motor) on one channel of the stick. Every cover,
[Elero group](#3-elero-groups-experimental) and [light](#lights-experimental) is
an entry of its own below the transmitter (a config subentry) with a device of
its own:

| What                     | Where                                                              |
| ------------------------ | ------------------------------------------------------------------ |
| Add a cover              | *Settings → Devices & services → Elero → Add cover*                |
| Change a cover           | ⚙ on the device page of the cover, or ⚙ next to it on the Elero page |
| Remove a cover           | ⋮ → *Delete* next to the cover on the Elero page                   |
| Add / change a group     | *Add Elero group*, ⚙ on the device page of the group               |
| Add / change a light     | *Add light*, ⚙ on the device page of the light                     |

**Add cover** asks for:

- *Name*: the name of the cover device, e.g. *Living room*. The entity ID is made
  from it (`cover.living_room`).
- *Channel*: only channels that are taught to the stick and not used yet are
  offered. If the stick could not be read, all channels 1 to 15 are offered. If
  every channel is in use, the menu says *All channels of this transmitter are
  already in use*.
- *Type*: the kind of receiver. It sets the icon and the device class in Home
  Assistant; it does not change how the receiver is controlled.

  | Type              | Device class |
  | ----------------- | ------------ |
  | Venetian blind    | `blind`      |
  | Roller shutter    | `shutter`    |
  | Awning            | `awning`     |
  | Interior shading  | `shade`      |
  | Rolling door      | `garage`     |

- *Supported functions*: which buttons and sliders the cover gets in Home
  Assistant. Up, down and stop are selected by default. The functions are
  described in [Controlling a cover](#controlling-a-cover). Select only the ones
  your receiver supports: for example, the tilt functions make sense for venetian
  blinds and for receivers that have an intermediate or ventilation position
  programmed.
- *Inverted direction (top = closed)* (default off): for awnings and other
  covers that are closed in their top end position. The top end position is then
  shown as closed (0 %) and the bottom end position as open (100 %), *open*
  sends DOWN and *close* sends UP. See
  [Awnings: inverted direction](#awnings-inverted-direction).
- *Ventilation position* (default 25 %) and *Intermediate position* (default
  75 %): where the programmed ventilation/tilting and intermediate positions of
  this receiver are, in percent (1–99, 0 = bottom, 100 = top). The receiver only
  reports that it stopped in one of these positions, not where they are, so Home
  Assistant shows the values you set here, as position and as tilt position. The
  position and tilt sliders use them too, see
  [Controlling a cover](#controlling-a-cover). Example: if the ventilation
  position of a roller shutter is just below the top, set it to 90 %. Values set
  here do not change the receiver; the positions themselves are still programmed
  with the remote. Note: some motors (e.g. the tested elero RolTop JA Soft) report
  "stopped in an undefined position" instead of "ventilation position" after the
  ventilation command; Home Assistant then shows 50 %, as the receiver gives no
  hint where it is.

  How to find the value: call up the position (double press on the remote, or
  the ventilation / intermediate command in Home Assistant) and estimate where
  the cover stands between bottom (0 %) and top (100 %). Example: a 150 cm blind
  lifted by about 15 cm is at 10 %; a blind that only opens its slats at the
  bottom is at a few percent (e.g. 5 %). If you reprogram the position in the
  motor with the remote later, change the value here as well, as Home Assistant
  cannot read it from the motor. Leave the defaults if you do not need it.
- *Tilt step time* (default 20 ms): the default length of the
  [tilt step](#tilt-step-turning-the-slats-a-little) of this cover.
- *Travel time up* and *Travel time down* (default 0 = off, in seconds): how long
  the cover needs from the bottom to the top and from the top to the bottom.
  With a travel time, Home Assistant estimates the position in percent from the
  time the cover moves and can move it to any position, see
  [Position from travel time](#position-from-travel-time). If only one is set,
  it is used for both directions. With *Learn travel times* on, they are filled
  in and kept up to date automatically.
- *Position at half travel time up* (default 0 = the same as down): the same on
  the way up, for covers that move differently up and down. When set, *Position
  at half travel time down* is used on the way down only.
- *Position at half travel time down* (default 50 %): where the cover is after half
  of its travel time, for covers that do not move evenly, such as roller
  shutters. It applies to both directions while the one up is 0. See
  [Position from travel time](#position-from-travel-time).
- *Learn travel times* (default on): measure every full run from one end
  position to the other started by Home Assistant and save the travel times
  learned from them. Turn it off to keep travel times set by hand. See
  [Learning the travel times](#learning-the-travel-times).

**Change cover** (the ⚙ on the device page of the cover) changes its name, type,
supported functions, the inverted direction, ventilation and intermediate position, tilt step time and
travel times, the position at half travel time and the learning of the travel
times. The channel cannot be changed; remove the cover and add it again on the other
channel instead.

**Deleting a cover** removes its entities and device. Elero groups keep their
other covers; a group that would be left with fewer than two covers is removed
as well.

After every change the transmitter is reloaded, so the change takes effect at
once, without a restart of Home Assistant. A learned travel time is saved
without a reload: the cover takes it over at once.

### 3. Elero groups (experimental)

*Add Elero group* combines two or more covers of the same transmitter into one
entity that sends **one** radio telegram to all its channels, so they would move at
exactly the same time. It asks for a name, the covers (at least two) and the
supported functions. Change a group with the ⚙ on its device page and delete it
on the Elero page (⋮ → *Delete*).

The state of a group is taken from its covers: it is opening or closing if any
cover is, closed if all covers are, and its position is the average position of
the covers. It is available as long as at least one cover is available. Its type
is the type of its covers if they all have the same one.

> **Note:** read [Limitations](#limitations) before you use Elero groups: with the
> tested stick only one cover of the group moves. A Home Assistant
> [cover group](https://www.home-assistant.io/integrations/group/) of the single
> covers works reliably instead; its covers get one command each, a fraction of a
> second apart.

### 4. Polling interval

The state of every receiver is asked for every **60 seconds**. Since 4.11.0 this
is fixed and no longer set under *Configure*: the Home Assistant developer
guidelines ask integrations to choose a sensible interval themselves instead of
offering it as a setting (quality scale rule *appropriate-polling*). An interval
set in an earlier version is removed automatically when upgrading.

Why polling is needed: Elero receivers never report a change on their own. The
stick only answers when it is asked, so the integration asks every receiver of a
transmitter for its state, one after another, once per interval. Covers and
lights of a transmitter are asked in the same cycle, in channel order; channels
not taught to the stick are skipped. Every question is
a radio telegram, and the Elero radio is designed for a few telegrams per hour per
receiver, so 60 seconds is a balance between quick updates and radio traffic.

What the interval affects: only changes that Home Assistant does not know about,
i.e. a cover moved with a hand-held remote, a wall switch or the motor's own
timer. Those show up at the next poll. Commands sent from Home Assistant are
followed right away by the fast polling described below, whatever the interval is.

How it is built: since 4.12.0 the polling uses Home Assistant's standard
`DataUpdateCoordinator`, one per transmitter, as the developer guidelines
recommend for polling integrations. Every cover, light, *Elero state* sensor and
position button reads the last answer of its receiver from it. For you nothing
changes: same interval, same fast polling, same order of commands and queries.

If you need a cover polled at other times, call the `homeassistant.update_entity`
action from an automation, as Home Assistant recommends. It asks only the
receiver of that entity, not the whole transmitter:

```yaml
automation:
  - alias: "Refresh the living room cover every 15 seconds"
    triggers:
      - trigger: time_pattern
        seconds: "/15"
    actions:
      - action: homeassistant.update_entity
        target:
          entity_id: cover.living_room
```

### 5. Fast polling while a cover moves

After a command from Home Assistant, the cover is asked for its state 2 seconds
later, and then every 2 seconds for as long as it reports that it is moving. So the
end position (top, bottom, intermediate, ventilation) shows up within a few
seconds after the cover stops. The same happens when a normal poll finds a cover
moving, e.g. because it was started with a remote. Fast polling stops when the
cover reports a stop position, or after 60 fast polls (2 minutes). Nothing needs
to be set up for this.

### 6. Commands before status queries

All covers of a transmitter share one serial line to the stick, and the stick
handles one telegram at a time. While a poll cycle runs, or several covers are
followed by fast polling, a few status queries can wait for the line at the same
time. A command from Home Assistant (open, close, stop, positions) does not queue
up behind them: it is the next telegram on the line.

How it works:

- **Commands first.** When the line becomes free, it goes to the most urgent
  waiting telegram: a **stop** first, then any other command, then the status
  queries. Telegrams of the same kind go in the order they arrived. So a command
  waits at most for the one telegram that is on the line already (normally a few
  tenths of a second, at most the 2 second answer timeout of the stick).
- **Retries make room.** If a receiver does not answer, its query is repeated up to
  three times. A command that arrives in the meantime goes between two attempts.
- **No duplicate queries.** If a query of a cover is still waiting for the line
  and another one for the same cover comes in (e.g. a fast poll and the normal
  poll cycle), the second one is dropped, because the waiting one brings the same,
  fresh state. This saves radio telegrams.

Nothing needs to be set up for this. With debug logging (*Settings → Devices &
services → Elero → ⋮ → Enable debug logging*), a dropped duplicate query is logged
as `Skipped 'Info' ... the same query is already waiting`.

### 7. Change the connection (Reconfigure)

If the stick moves to another port or the ser2net server gets another address,
open the three-dot menu (⋮) of the transmitter entry and choose **Reconfigure**.
Pick or enter the new serial port, or the new address. The connection is tested
before it is saved; a port that belongs to another stick is refused with *This port
belongs to a different transmitter stick*. Covers, groups and settings are kept.

A local stick is also found again automatically: if its configured port does not
exist any more at startup, the integration looks for a stick with the same serial
number on the other ports.

### 8. Remove the integration or a device

Deleting the transmitter entry removes all its covers, groups and sensors.
A single cover, group or light is removed on the Elero page with ⋮ → *Delete*
next to it. Devices that are no longer configured (e.g. left over after a change) can
be deleted on their device page with *Delete*.

## Devices and entities

Every transmitter is a device, named *Elero Transmitter* followed by the serial
number of the stick (model *Centero Transmitter Stick*). Each cover and each Elero group is a device of
its own, connected via the transmitter, so you can give every cover its own area.
A cover device has these entities:

| Entity                         | Example                                     | What it is                     |
| ------------------------------ | ------------------------------------------- | ------------------------------ |
| Cover                          | `cover.living_room`                         | controls the receiver          |
| *Elero state* sensor           | `sensor.living_room_elero_state`            | the raw state of the receiver  |
| *Ventilation position* button  | `button.living_room_ventilation_position`   | calls up the ventilation position (disabled by default) |
| *Intermediate position* button | `button.living_room_intermediate_position`  | calls up the intermediate position (disabled by default) |

Home Assistant shows them as *Living room*, *Living room Elero state*, *Living
room Ventilation position* and *Living room Intermediate position* (see
[Position buttons](#position-buttons)). Rename a cover or group device, or give it an area, on its device page; the name set with
*Change cover* (⚙ on the device page) is the one the device gets when it is
created.

The entity IDs are made by Home Assistant from the device name and the entity
name, as for every integration; the integration does not set them itself. The
entity names (*Elero state*, *Ventilation position*, *Intermediate position*) are
taken in the language of Home Assistant, so with Home Assistant in Hungarian a
new cover gets `sensor.living_room_elero_allapot`. Entity IDs that already exist
never change, also not when the language or the device name changes; rename
them on the entity settings page if you want.

Unique IDs are `<serial number>_<channel>` for covers (the same as in version 3.x),
`<serial number>_group_<group id>` for groups,
`<serial number>_<channel>_elero_state` for the state sensors,
`<serial number>_<channel>_ventilation` and `<serial number>_<channel>_intermediate`
for the position buttons and
`<serial number>_light_<channel>` for [lights](#lights-experimental).

## Controlling a cover

Elero receivers do not report or accept an exact position in percent. They know
four positions: **top** (up), **bottom** (down), the **intermediate position** and
the **ventilation / tilting position**. The last two are programmed into the
receiver with the hand-held remote (see the manual of your motor); the stick can
only call them up. On venetian blinds the ventilation position usually turns the
slats; on roller shutters it opens the ventilation slits.

The supported functions map to Elero commands like this:

| Function           | Home Assistant action      | Elero command                                     |
| ------------------ | -------------------------- | ------------------------------------------------- |
| Up                 | `cover.open_cover`         | up (to the top end position)                      |
| Down               | `cover.close_cover`        | down (to the bottom end position)                 |
| Stop               | `cover.stop_cover`         | stop                                              |
| Set position       | `cover.set_cover_position` | the closest fixed position, see below; with travel times any position, see [Position from travel time](#position-from-travel-time) |
| Open tilt          | `cover.open_cover_tilt`    | intermediate position                             |
| Close tilt         | `cover.close_cover_tilt`   | ventilation / tilting position                    |
| Stop tilt          | `cover.stop_cover_tilt`    | stop                                              |
| Set tilt position  | `cover.set_cover_tilt_position` | the closer of ventilation and intermediate position, see below |

**Position slider** (*Set position*): the slider moves the cover to the closest
of its four Elero positions: 0 (down), the ventilation position, the intermediate
position and 100 (up). Exactly halfway between two positions, the lower one wins.
With the default ventilation (25 %) and intermediate (75 %) positions:

| Slider value | Command                | Position shown afterwards |
| ------------ | ---------------------- | ------------------------- |
| 0–12         | down                   | 0                         |
| 13–50        | ventilation / tilting  | 25                        |
| 51–87        | intermediate           | 75                        |
| 88–100       | up                     | 100                       |

With the ventilation position set to 90 % and the intermediate position to 40 %
(*Change cover*), it is 0–20 down, 21–65 intermediate, 66–95 ventilation and
96–100 up.

**Tilt slider** (*Set tilt position*): calls up the closer of the ventilation and
intermediate position of the cover, the lower one when exactly halfway. With the
defaults (25 % and 75 %) that is 0–50 ventilation and 51–100 intermediate; with
ventilation 90 % and intermediate 40 % it is 0–65 intermediate and 66–100
ventilation.

So to call up the ventilation position from an automation, use
`cover.close_cover_tilt` or `cover.set_cover_position` with the ventilation
position of the cover (25 by default); for the intermediate position use
`cover.open_cover_tilt` or the intermediate position (75 by default). Elero
groups always use the defaults 25 and 75.

### Position from travel time

Elero receivers never report a position in percent, only "top", "bottom",
"moving", "stopped somewhere" and the programmed positions. So without more
information Home Assistant cannot show where a cover stopped halfway, and the
position slider can only call up the four fixed positions. Apple Home (HomeKit)
stops a cover by setting its current position, so there *Stop* did not work.

With the travel times of a cover set (*Change cover* → *Travel time up* /
*Travel time down*), it works like this:

- **Position shown:** when Home Assistant sends UP or DOWN, it takes the time the
  command was written to the stick (the motor starts then; the stick confirms
  it only 0.5–1 second later, after the radio round trip) and counts the
  position from it: with 20 seconds
  for a full run, 5 seconds of moving up from the bottom is 25 %. The position is
  updated every second while the cover moves. When the receiver reports the top
  or bottom end position, the position is set to 100 or 0, so small errors do
  not add up. The ventilation and intermediate positions show the values set
  for the cover.
- **Set position:** `cover.set_cover_position` (the slider, an automation, a
  voice assistant, Apple Home) moves the cover up or down and sends STOP when the
  estimate reaches the target. The STOP is written exactly then, and its own
  write time ends the estimate, so the waiting for the stick's answers does
  not make the cover overshoot. 0 and 100 are plain DOWN and UP, without STOP.
  Any other command (open, close, stop, tilt) cancels a pending STOP. This
  replaces the "closest fixed position" behaviour of the position slider for
  this cover; the ventilation and intermediate positions are still reached with
  the tilt functions and the [position buttons](#position-buttons).
- **After a restart** the last position is restored, unless the receiver reports
  an end position.
- **The *Set position* function is added automatically**; you do not have to
  select it in *Supported functions*.
- **The STOP is not held up by status queries.** A status query holds the
  serial line until the receiver answers (up to 2 seconds), and a STOP cannot
  interrupt it. So in the 2.5 seconds before a timed STOP, no query is started
  on that stick: the 60 second poll cycle skips it (the next cycle asks again),
  and fast polls run right after the STOP. This is checked again before every
  attempt of a query, so a query that started earlier and got no answer is not
  retried in that time either (the log shows `Deferred 'Info' ... a timed stop
  is due`). The guard lasts until the STOP is sent, also when it is late, and
  the polls held back are combined into one query right after it.
- **A late "moving" after STOP is ignored.** A receiver may still report moving
  in the first poll after a STOP. Within 3 seconds after the STOP this does not
  restart the estimate; a later movement is handled as usual.

The travel times are learned automatically (see
[Learning the travel times](#learning-the-travel-times)): open and close the
cover fully once with Home Assistant, and it has them. You can also measure
them yourself and enter them.

How to measure the travel times by hand: move the cover fully to the bottom with the
remote, wait until it stops, then press UP and measure with a stopwatch until it
stops at the top: that is *Travel time up*. Then press DOWN and measure until it
stops at the bottom: that is *Travel time down*. Up is usually slower than down.
On venetian blinds, start the stopwatch at the press of the button, so the
turning of the slats at the start is included. Measure two or three times and
take the average; one decimal is enough.

**Roller shutters do not move evenly.** At the top the curtain is rolled up
thick, so it moves faster; at the bottom the last seconds only close the gaps
between the slats. So after half of the travel time a roller shutter is often
well below the middle (in a test, two thirds down). *Position at half travel
time down* corrects this: set the position to 50 % in Home Assistant, estimate where
the cover stops (e.g. 33 % if it went two thirds down) and enter that value.
The estimate then follows two straight lines through that point, in both
directions. Leave 50 % for covers that move evenly, such as most venetian
blinds.

**Up and down can differ.** On the way up a roller shutter first only opens
the gaps between the slats, then rolls up ever faster, so the same midpoint
may fit going down but not going up (in a test, 50 % from closed stopped at
about two thirds open). Then set *Position at half travel time up* as well:
from fully closed, set the position to 50 % and estimate where the cover
stops (e.g. 67 % if it is two thirds open, then fine-tune: higher if it still
goes too far). *Position at half travel time down* is then used on the way down
only. When the cover turns around, the estimate continues on the curve of the
new direction from the same position, so it does not jump. With 0 (the
default) both directions use *Position at half travel time down*. Asked for in
[#90](https://github.com/W00D00/home-assistant-elero/issues/90) by
[@Ric3200](https://github.com/Ric3200).

Limits of the estimate:

- **It is an estimate.** The radio round trip of the stick varies (about
  0.1–1 second), and soft start/stop motors move slower at the start and the
  end, so expect a few percent of error; short moves (e.g. 90 % → 85 %) are the
  least exact. Every end position resets the error.
- **Movements with the remote are not timed.** Home Assistant learns about them
  only at the next poll (at most 60 seconds later), without knowing when they
  started. Until the next end position the position is unknown then, and
  *Set position* answers "position unknown": open or close the cover fully once,
  with Home Assistant or the remote. A remote movement that ends at the top or
  the bottom simply shows 100 or 0.
- **Venetian blinds:** the percentage is the height of the blind; the slats are
  closed after a stop on the way down and open after a stop on the way up.
- **Elero groups** do not get the time based *Set position*; their commands still
  update the estimate of their covers.
- If the STOP telegram is lost or Home Assistant restarts while the cover
  moves, the cover goes to its end position, as with a plain UP or DOWN.

**Checking the timing.** With debug logging (*Settings → Devices & services →
Elero → ⋮ → Enable debug logging*), every command shows how long it waited for
the serial line and how long the answer took (`waited 0.00 s for the line,
answer after 0.74 s`), *Set position* logs the planned move
(`set position 40.0 from 0.0 (100 = top), up for 8.00 s`), and the timed STOP
logs how late its timer fired and how late it was written, with the estimate
at that moment (`timed stop written 0.01 s after it was due ..., estimate 40.0,
target 40.0`). If a cover still stops in the wrong place while these values
are small, adjust *Position at half travel time down*.

**Lost answers.** If the stick gets no answer to a command within 2 seconds, it
is sent again (up to three times). The receiver usually did act on the first
telegram (only its answer was lost), and a repeated UP or DOWN does not stop a
moving motor, so the estimate and the timed STOP count from the first attempt.
If the target was already passed by the time the command returns (a short
move), the STOP goes out at once. The debug log shows every attempt, also one
without an answer (`No answer from transmitter ... attempt 1, ... gave up after
2.00 s`, and `written 2.01 s after the first attempt` on the retry). These improvements came from
the measurements of [@Ric3200](https://github.com/Ric3200) in
[#90](https://github.com/W00D00/home-assistant-elero/issues/90).

Without travel times (the default) nothing changes, until the cover has been
opened or closed fully with Home Assistant and has learned them.

#### Learning the travel times

Measuring with a stopwatch is tedious with many covers, and the travel time
changes a little with the weather (motors are slower in the cold). So every
full run is a measurement:

- **Which runs count:** a run started by Home Assistant (button, automation,
  voice assistant, group) in a confirmed end position that goes to the other
  end position without any other command, STOP, programmed position or error on
  the way. Opening in the morning and closing in the evening are just that.
  Runs started with the remote never count, as Home Assistant does not know
  when they started.
- **How it is measured:** from the moment the stick confirmed the command to
  the arrival in the end position. The receiver only answers when asked, so
  around the expected arrival (from 90 % of the travel time on) it is asked
  every half second instead of every 2 seconds, and the middle between the last
  "moving" and the first end position answer is taken as the arrival. Some
  motors back off a little right after reaching the top to relieve the curtain
  and report "moving down" for a moment; that answer marks the arrival too.
- **What is saved:** the median of the last five good runs of each direction,
  so one bad run does not spoil it. It is written into *Travel time up* /
  *Travel time down* of the cover when it differs by 0.2 seconds or more, and
  the cover uses it at once, without a reload. The runs are saved with it, so
  they survive a restart.
- **A cover without travel times** gets them after its first full run, and
  with them the position in percent and *Set position*, at once and without a
  reload.
- **Dropped runs:** a run that differs more than 15 % from the learned time, or
  whose arrival is not clear (more than 3 seconds between the last two
  answers), is dropped. The [diagnostics](#diagnostics) list the runs, the
  learned times and the last dropped runs with the reason.
- **Turning it off:** switch off *Learn travel times* in *Change cover* to keep
  travel times set by hand. Changing a travel time by hand while learning is on
  starts the learning anew from it.

How exact it is: on a test installation, runs of the same cover differed by
up to 1.5 seconds on a 22 second roller shutter (going down) and by less than
1 second on a 68 second venetian blind; the median of five runs evens this
out to about 1–2 % of the position. *Position at half
travel time* (down and up) cannot be learned, as the receiver reports nothing in the
middle; set it by hand.

Requested in [#35](https://github.com/W00D00/home-assistant-elero/issues/35) by
@bit72, @Schnabulation, @u20p17, @ma-ku and @thomaskonrad, and on the forum by
Andy and nuki47. The idea follows the `TravelCalculator` of
[xknx](https://github.com/XKNX/xknx). Learning the travel times was suggested in
[#83](https://github.com/W00D00/home-assistant-elero/issues/83) by @u20p17,
after the calibration of Shelly cover devices.

### Awnings: inverted direction

Elero receivers report their *top* and *bottom* end position, and Home Assistant
shows the top end position as open (100 %) and the bottom as closed (0 %). That
is right for blinds and roller shutters, but on most awnings the UP button of the
remote rolls the fabric in: the top end position is the closed awning. Turn on
*Inverted direction (top = closed)* in the cover settings (⚙ on the device page
of the cover) for such a cover. Then:

| Receiver reports / command            | Shown in Home Assistant            |
| ------------------------------------- | ---------------------------------- |
| Top end position (`top_position_stop`) | Closed, 0 %                        |
| Bottom end position (`bottom_position_stop`) | Open, 100 %                 |
| Moving up / moving down               | Closing / opening                  |
| *Open* / *Close*                      | sends DOWN / UP                    |
| Position slider 0 / 100 %             | sends UP / DOWN                    |

- The *Ventilation position* and *Intermediate position* (%) are on the same
  inverted scale: set them as the slider should show them (0 % = rolled in).
- With [travel times](#position-from-travel-time), the position in percent and
  the position slider are inverted as well. *Travel time up* and *Travel time
  down* keep the directions of the motor: *up* is the time with the UP button
  of the remote (rolling in), *down* the time with the DOWN button (rolling
  out). [Learning](#learning-the-travel-times) works the same way.
- The [tilt step](#tilt-step-turning-the-slats-a-little) action, the
  [position buttons](#position-buttons) and the
  [Elero state sensor](#elero-state-sensor) are not inverted: they name the
  directions and states of the motor.
- An [Elero group](#3-elero-groups-experimental) sends one telegram to all its
  covers, so it inverts *open* and *close* only if all its covers have the
  setting on. Put covers with and without it in different groups; a mixed group
  follows the covers without it, and a warning is logged.
- It is off by default, so nothing changes after updating. Turn it on only if
  your awning shows *open* when it is rolled in. If you have inverted the state
  with template covers before, those are no longer needed.

### Position buttons

Dashboards and voice assistants usually offer only open, close, stop and a
position in percent for a cover. The tilt services that call up the programmed
positions are hard to reach from there, and a voice command like "set the living
room shutter to 75 %" is not always passed on as a position. So every cover
device also has two buttons:

- **Ventilation position**: sends the ventilation / tilting command, the same as
  `cover.close_cover_tilt` (icon: wind).
- **Intermediate position**: sends the intermediate position command, the same as
  `cover.open_cover_tilt`.

The buttons are **disabled by default**, because a receiver without programmed
positions does not react to them, and most covers would get two buttons they do
not need. To use them on a cover:

1. Open *Settings → Devices & services → Elero* and the device of the cover.
2. Under *Entities*, click *+N entities not shown* and select the button.
3. Open its settings (gear icon), switch on *Enabled* and click *Update*. Home
   Assistant enables it after about 30 seconds (or reload the integration).

A button is unavailable whenever its cover is, e.g. when the receiver does not
answer or its channel is not taught to the stick. Pressing it moves the cover;
the cover and the *Elero state* sensor then show the new position like after the
tilt service. Elero groups have no buttons; use the tilt services of the group
instead.

Examples:

- **Dashboard**: add a *Button* card (or a *Tile* card of the button) with the
  entity `button.living_room_ventilation_position`, or add the buttons to the
  *Entities* card of the cover.
- **Voice assistants**: expose the button entity to the assistant (Assist, or
  Alexa / Google Assistant via Home Assistant Cloud). With Alexa, one routine
  per position that presses the button replaces the earlier workaround with a
  script or a percentage.
- **Automations**:

  ```yaml
  action: button.press
  target:
    entity_id: button.living_room_intermediate_position
  ```

Renaming a cover device also renames its buttons in the UI; the entity IDs keep
the name the cover had when the button was created.

### Tilt step (turning the slats a little)

On the hand-held remote, a short press turns the slats of a venetian blind by a
small step. The action **Elero: Tilt step** (`elero.tilt_step`) does the same: it
sends UP or DOWN and then STOP.

```yaml
action: elero.tilt_step
target:
  entity_id: cover.dining_room
data:
  direction: up       # or down
  duration: 20        # optional, milliseconds
```

- *direction*: `up` or `down`.
- *duration* (optional, 0–10000 ms): the time between UP/DOWN and STOP. Without
  it, the *Tilt step time* of the cover is used (⚙ on the device page →
  *Change cover*, default 20 ms).

The STOP is sent once the stick has confirmed UP or DOWN, plus the duration, and
it goes before any status query waiting for the serial line. The radio round
trip therefore adds to the movement: even with a duration of 0 the cover moves a
little. The round trip varies from about 0.15 to 1 second per telegram, so the
steps are not all exactly the same size. Try a few values to find the step you
like; it depends on the motor. Measured on an elero RolTop JA Soft venetian
blind: 0 ms barely moves the slats, 20 ms turns them a little, 150 ms noticeably
and 300 ms opens them a lot.

The step is not exactly the same as a short press on the remote: the remote
sends a different radio telegram that the stick cannot send. Sending "button
released" after UP (as for lights) does not work either; the tested motor then
runs on to the top. The action also works for an Elero group (all its covers step together) and for any
cover type, e.g. to move a roller shutter a few centimetres.

Tip: to get tilt step buttons on a dashboard, create two scripts (one `up`, one `down`) or
use a button card with `tap_action` calling `elero.tilt_step`.

### Cover state

The cover entity has the standard Home Assistant states `open`, `closed`,
`opening` and `closing`. Right after a command the expected state is shown
(e.g. *opening*), and it is corrected by the answer of the receiver. The reported
positions:

| Elero state                                  | Cover state | Position | Tilt |
| -------------------------------------------- | ----------- | -------- | ---- |
| Top end position                             | open        | 100      | 50   |
| Bottom end position                          | closed      | 0        | 50   |
| Intermediate position                        | open        | 75*      | 75*  |
| Ventilation / tilt position                  | open        | 25*      | 25*  |
| Top end position, tilted                     | open        | 25*      | 25*  |
| Bottom end position, intermediate            | closed      | 75*      | 75*  |
| Moving up / down                             | opening / closing | 50 | 50   |
| Stopped in between                           | open        | 50       | 50   |
| Blocked, overheated, timeout, no information | unknown     | unknown  | unknown |

\* The ventilation (25) and intermediate (75) positions are the defaults; each
cover shows its own values if set with *Change cover*, as position and as tilt.

The cover also has the attributes `channels` (its channel, a list for groups)
and `elero_state` (the raw Elero state). The `elero_state` attribute of covers
is **deprecated** since 4.15.0 and will be removed in 5.0.0: use the
[Elero state sensor](#elero-state-sensor) of the cover instead, for example
`{{ states('sensor.living_room_elero_state') }}` instead of
`{{ state_attr('cover.living_room', 'elero_state') }}`. Lights keep their
`elero_state` attribute, as they have no *Elero state* sensor.

A cover is **unavailable** when the stick is not connected, when its channel is not
taught to the stick (see
[Channels not taught to the stick](#channels-not-taught-to-the-stick)), or when the receiver did not answer the last poll or command
(three attempts, two seconds each). It becomes available again at the next
successful poll. Blocked, overheated and timeout answers are also written to the
log as errors.

### Elero state sensor

The *Elero state* sensor shows the raw state the receiver reported, which is more
detailed than the cover state. Its possible values:

| Value (translated name)             | Meaning                                              |
| ----------------------------------- | ---------------------------------------------------- |
| `top` (Top end position)            | fully up                                             |
| `bottom` (Bottom end position)      | fully down                                           |
| `intermediate` (Intermediate position) | stopped in the programmed intermediate position   |
| `ventilation` (Ventilation / tilt position) | stopped in the programmed ventilation / tilt position |
| `top_tilt` (Top end position, tilted) | at the top, slats tilted                           |
| `bottom_intermediate` (Bottom end position, intermediate) | at the bottom, in intermediate position |
| `moving_up`, `moving_down`          | moving                                               |
| `stopped` (Stopped in between)      | stopped somewhere in between                         |
| `blocking` (Blocked)                | the motor is blocked by an obstacle                  |
| `overheated` (Overheated)           | the motor is overheated, wait until it cools down    |
| `timeout` (Timeout)                 | the motor ran too long                               |
| `switched_on`, `switched_off`       | answer of a switching receiver (e.g. a light)        |
| `no_information` (No information)   | the receiver has no state to report                  |

As it is an enum sensor, its values can be used directly in automations, for
example to get a notification when a cover is blocked:

```yaml
automation:
  - alias: "Notify when a cover is blocked"
    triggers:
      - trigger: state
        entity_id: sensor.living_room_elero_state
        to: blocking
    actions:
      - action: notify.notify
        data:
          message: "The living room blind is blocked."
```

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

### Connection problems

Every command is tried up to three times. If the serial port or the ser2net
connection is lost, the integration reconnects by itself. If the stick cannot be
reached when Home Assistant starts, Home Assistant retries the setup of the
transmitter in the background until the stick is back; its covers are unavailable
meanwhile.

For a closer look, enable debug logging (*Settings → Devices & services → Elero →
⋮ → Enable debug logging*): every telegram is logged with the command, the raw
bytes, the answer and the attempt number.

When a cover or light stops answering, one line is written to the log at *info*
level ("... is unavailable: ..."), and one more when it answers again ("... is
available again"); failed polls in between are not logged again. If **no**
receiver of a transmitter answers in a whole poll cycle (e.g. the stick hangs or
the ser2net connection is gone), all its entities become unavailable and Home
Assistant logs one error ("Error fetching elero transmitter ... data: Could not
poll the Elero transmitter ..."), and one info line when the next cycle works
again ("Fetching elero transmitter ... data recovered"). A command that
cannot be sent shows a translated error message in the Home Assistant UI.

### Diagnostics

For a bug report, download the diagnostics of the transmitter: *Settings →
Devices & services → Elero → ⋮ → Download diagnostics*. The file contains the
settings of the transmitter and of its covers, groups and lights, the channels
taught to the stick, the channels missing on it, the last state and
availability of every cover, and the polling: interval, whether the last cycle
worked (and its error), the channels being polled fast right now and the last
answer of every channel, and per cover the learning of the travel times
(the runs, the learned times and the last dropped runs). The network address of a remote (ser2net)
transmitter is replaced by `**REDACTED**`. Please attach this file to the issue.

### Channels not taught to the stick

Every cover and light uses a channel of the stick, and the receiver must be taught
to that channel. If a configured channel is missing on the stick, the receiver
never answers. Before 4.8.0 the integration kept asking it anyway; every
unanswered query could hold up the serial line, so the other covers
could react slowly. This happens when a channel was never taught, or when the stick
lost it, for example after a power cut.

What the integration does:

- When the transmitter is set up, it reads the taught channels of the stick
  (*Easy Check*) and compares them with the configured covers and lights.
- A cover or light whose channel is missing is **unavailable** and is **not
  polled**, so it does not slow down the others.
- A repair notice **Elero channels not taught to the stick** lists the missing
  ones by name and channel, and a warning is written to the log.
- The stick is checked again **every hour**. If you teach the channel again, the
  notice disappears and the cover or light becomes available at the next poll,
  without a restart. If the stick loses a channel later, the notice appears then.

To fix it, teach the receiver to the channel again (see the *Centero Operation
instruction* on [Elero's downloads page](https://www.elero.com/en/downloads-service/downloads/)),
or delete the cover or light on the Elero page if you no longer use it. Nothing
needs to be set up for this check.

### Repair notices

The integration may create these notices under *Settings → System → Repairs*:

- **Elero YAML configuration is deprecated**: the YAML configuration of
  version 3.x has been imported. Remove the `elero:` section and the covers with
  `platform: elero` from `configuration.yaml` and restart Home Assistant.
- **Elero YAML configuration could not be fully imported**: lists the
  transmitters and covers that could not be imported. See
  [Migration from version 3.x](#migration-from-version-3x-yaml).
- **Elero channels not taught to the stick**: configured covers or lights whose
  channel is missing on the stick. It disappears by itself once they are taught
  again or removed. See
  [Channels not taught to the stick](#channels-not-taught-to-the-stick).
- **The elero_state attribute of Elero covers will be removed** (since 4.15.0):
  shown when covers are configured. Change automations, scripts, templates and
  dashboards that read the `elero_state` attribute of a cover to the
  [Elero state sensor](#elero-state-sensor), then ignore the notice (it does
  not come back). The attribute is removed in 5.0.0.

## Lights (experimental)

Besides cover motors, Elero also makes radio receivers that switch or dim a
light. Such a receiver can be added as a Home Assistant **light** entity.

> **Only tested by a few users.** The commands come from the light branch of
> [matrixx567](https://github.com/matrixx567)'s fork. [hf31](https://github.com/hf31)
> tested switching and dimming with a Weinor BiRec LED dimmer
> ([#87](https://github.com/W00D00/home-assistant-elero/issues/87)).
> If you have such a receiver, please tell us in an
> [issue](https://github.com/W00D00/home-assistant-elero/issues) whether it works.

### Set up a light

1. Teach the receiver into a channel of the stick, like a cover (see the
   *Centero Operation instruction*).
2. *Settings → Devices & services → Elero → Add light*.
3. Enter a **name**, pick the **channel** (only taught channels without a cover
   or light are offered) and switch on **Dimmable** if the receiver is a dimmer.
4. **Dim hold time** (dimmers only, 0.1–5 s, default 1 s): how long *Dim up*
   and *Dim down* hold the button, see [Dimming](#dimming).

*Change light* (⚙ on the device page of the light) changes the name,
*Dimmable* and the *Dim hold time* (the channel stays); delete a light on the Elero page. The channels of covers and lights never overlap: a
channel used by a light is not offered for a cover and the other way round.

Each light is a device of its own (model *Elero light* or *Elero dimmer*),
connected via the transmitter, with one entity, e.g. `light.terrace`. There is
no *Elero state* sensor for lights; the raw state is in the `elero_state`
attribute of the light.

### What the light does

The receiver is controlled like with a hand-held remote:

| Home Assistant action       | Command sent to the receiver                     |
| --------------------------- | ------------------------------------------------ |
| Turn on                     | UP, then *button released* (a short press)       |
| Turn off                    | STOP                                             |
| Effect *Dim up*             | UP, held for the *Dim hold time*, then *button released* |
| Effect *Dim down*           | DOWN, held for the *Dim hold time*, then *button released* |
| Effect *Stored brightness (UP button)* (`min_brightness`)  | the ventilation command, see [Stored brightness](#stored-brightness)  |
| Effect *Stored brightness (DOWN button)* (`max_brightness`) | the intermediate command, see [Stored brightness](#stored-brightness) |

The effects are only offered for lights marked *Dimmable*. Elero dimmers do not
report a brightness in percent, so the light has no brightness slider; it is
either on or off.

### Dimming

An Elero dimmer behaves like its hand-held remote: a **short press** of UP only
switches the light on, and the brightness changes **only while UP or DOWN is
held**, until the maximum or minimum is reached. So *Dim up* and *Dim down*
send UP or DOWN, wait for the **Dim hold time** and only then send *button
released*. Each call is one brightness step:

- a longer hold time gives a bigger step, a shorter one a finer step;
- the time it takes your dimmer to go from minimum to maximum is the longest
  useful hold time;
- call the effect several times (e.g. in a script) for a bigger change.

With a Weinor BiRec LED dimmer and the default 1 s, about 5 steps go from
minimum to maximum brightness (tested by hf31 in #87).

Example: one step brighter from a dashboard button or an automation:

```yaml
action: light.turn_on
target:
  entity_id: light.terrace
data:
  effect: dim_up
```

While the button is held (up to the last 2.5 s of the hold), the regular status
queries of the stick wait, like before a timed stop of a cover. Commands, e.g.
to covers, still go out right away. The default 1 s is a good start. Before version 4.20.0, *Dim up* and *Dim down* were a short press
and did nothing on a light that was already on
([#87](https://github.com/W00D00/home-assistant-elero/issues/87)).

### Stored brightness

A dimmer can store two brightness levels, like a cover motor stores its
ventilation and intermediate position. You program them with your hand-held
remote (see its manual); Home Assistant can only call them up:

| Effect in the user interface         | Value in automations | Calls up                             |
| ------------------------------------ | -------------------- | ------------------------------------ |
| *Stored brightness (UP button)*      | `min_brightness`     | the level stored with UP + STOP (the ventilation command) |
| *Stored brightness (DOWN button)*    | `max_brightness`     | the level stored with DOWN + STOP (the intermediate command) |

To store a level with a Weinor BiEasy 5M remote (tested by MatzeAb in
[#98](https://github.com/W00D00/home-assistant-elero/issues/98)):

- **UP button**: hold UP until the light has the level you want, then also
  press STOP.
- **DOWN button**: hold DOWN until the light has the level you want, then also
  press STOP.

They are **not** the darkest and the brightest level: which brightness you get
depends only on what is stored in the receiver. Before version 4.20.3 they were
called *Minimum brightness* and *Maximum brightness*, which was misleading
([#98](https://github.com/W00D00/home-assistant-elero/issues/98)); the values in
automations kept their old names, so existing automations still work.

### Button released and light state

The *button released* telegram (payload `0x00`) tells the receiver that the
button was let go, so it sees a short press. It is only sent for lights; covers
never get it. If the stick does not confirm it, that is not an error and it is
not repeated.

The state comes from the receiver. Some receivers report light states, others
(e.g. a Weinor LED dimmer) the states of a cover:

| Answer of the receiver (`elero_state`) | Light   |
| -------------------------------------- | ------- |
| `switching device switched on`         | **on**  |
| `switching device switched off`        | **off** |
| `intermediate position stop`           | **on** (stored brightness, DOWN button) |
| `tilt ventilation position stop`       | **on** (stored brightness, UP button) |
| `top position stop`                    | **off** |
| `bottom position stop`                 | **on** (full brightness) |
| `stopped in undefined position`        | **on** (dimmed) |

Any other answer leaves the state as it was. The last three count only in the
answer to a status query: in the answer to a command the receiver may still
report its state from before the command. Lights are polled in the same cycle and with
the same [polling interval](#4-polling-interval) as the covers, and answer every
command with their new state.

## FAQ

Short answers to questions that come up often on the
[Home Assistant forum](https://community.home-assistant.io/t/elero-usb-transmitter-to-control-elero-and-weinor-products/52740)
and in the issues. Each answer links to the section with the details.

**A command is slow, or a cover sometimes does not react. Why?**

The stick sends one telegram at a time over radio and waits up to 2 seconds for
an answer. Commands from Home Assistant go before status queries, so a command
waits at most for the one telegram already on the line (see
[Commands before status queries](#6-commands-before-status-queries)). Commands
are tried up to three times. If one cover is often slow or unavailable, check
the [repair notices](#repair-notices) for channels not taught to the stick and
the distance between the stick and the receiver; with a USB extension cable the
stick can be placed more centrally. Debug logging shows every telegram and every
retry (see [Connection problems](#connection-problems)).

**My awning shows *open* when it is rolled in. Can this be inverted?**

Yes: turn on *Inverted direction (top = closed)* in the settings of the cover
(⚙ on its device page). The top end position is then closed and *open* rolls the
awning out; see [Awnings: inverted direction](#awnings-inverted-direction).

**A cover is unavailable and there is a notice *Elero channels not taught to the stick*.**

The receiver is not taught to that channel of the stick (any more), for example
after a power cut. Teach it again; the cover comes back within an hour without a
restart. See [Channels not taught to the stick](#channels-not-taught-to-the-stick).

**A cover is always unavailable, but the hand-held remote moves it, and the stick reports its channel as taught.**

The stick asks the receiver for its state and gets no answer, so the debug log
shows *No response from transmitter ... to 'Info'* for that channel. *Easy
Check* only lists the channels stored in the stick; it does not tell whether
the motor on that channel answers. Usually the channel of the stick still holds
an old pairing, e.g. to a motor that was reset or replaced, or the receiver is
too far from the stick. First try with the stick close to the cover (USB
extension cable). If that does not help, delete the channel from the stick and
teach it to the receiver again, following the manual of the stick; the
hand-held remotes keep working. This solved
[#92](https://github.com/W00D00/home-assistant-elero/issues/92), where channels
1–4 were unavailable while 5–9 worked.

**The ventilation or intermediate position does nothing.**

These positions are programmed into the motor with the hand-held remote, the
integration only calls them up. If none is programmed, nothing happens. Many
motors also reach them only from one direction: on venetian blinds with elero RolTop
JA Soft motors, for example, the ventilation (tilt) position works from the
bottom end position and does nothing when the blind is at the top. Try the same
button on the remote: if the motor does not react there either, it is a motor
setting, not the integration. To show the right percentage for these positions,
set them per cover with *Change cover* (see [Covers](#2-covers)). Some motors
report "stopped" instead of "ventilation position"; Home Assistant then shows
50 %.

**Can the stick be connected to another machine?**

Yes, plug it into for example a Raspberry Pi near the covers and use ser2net;
add the transmitter with *Network (ser2net)*. See
[Remote transmitter with ser2net](#remote-transmitter-with-ser2net).

**How do I change the polling interval?**

It is fixed at 60 seconds since 4.11.0, as the Home Assistant developer
guidelines ask. To refresh a cover more often, call `homeassistant.update_entity`
from an automation; there is an example in
[Polling interval](#4-polling-interval). Commands from Home Assistant are
followed by fast polling every 2 seconds anyway.

**I moved a cover with the remote and Home Assistant shows the old state.**

Elero receivers never report a change on their own, so Home Assistant learns
about it only at the next poll, at most 60 seconds later. Once a poll finds the
cover moving, it is followed every 2 seconds until it stops (see
[Fast polling while a cover moves](#5-fast-polling-while-a-cover-moves)).

**What should I attach to a bug report?**

The diagnostics file (*Settings → Devices & services → Elero → ⋮ → Download
diagnostics*, see [Diagnostics](#diagnostics)) and, if you can, the debug log.
The network address of a ser2net transmitter is removed from the file.

**There is a notice that the `elero_state` attribute will be removed.**

Since 4.15.0 the `elero_state` attribute of covers is deprecated; it will be
removed in 5.0.0. Read the *Elero state* sensor of the cover instead, e.g.
`{{ states('sensor.living_room_elero_state') }}`, then ignore the notice. See
[Elero state sensor](#elero-state-sensor). Lights keep their attribute.

**Can Home Assistant show and set a position in percent?**

Yes, once the cover has travel times. They are learned automatically from the
first full opening and closing with Home Assistant, or you enter them yourself
(*Change cover* → *Travel time up* / *down*). The position is then estimated from
the time the cover moves, and `cover.set_cover_position` moves it and stops in
time. This also makes *Stop* work in Apple Home. It is an estimate (a few
percent), and movements with the remote are not timed. See
[Position from travel time](#position-from-travel-time).

**Does it work with the Centero Home gateway?**

No, this integration talks only to the Elero Transmitter Stick over USB (or
ser2net). For the Centero Home gateway there is a separate integration that
uses the gateway's local network interface:
[homeassistant-CenteroHome](https://github.com/riptide94/homeassistant-CenteroHome)
by [riptide94](https://github.com/riptide94) (installed as a HACS custom
repository; not tested here). See also
[#50](https://github.com/W00D00/home-assistant-elero/issues/50).

**Can the integration use the quiet (whisper) drive of newer motors?**

Not at the moment. Some newer Elero motors can travel slower and quieter, and
the Centero Home gateway has separate "silent up" and "silent down" commands
for them (codes `19` and `1A` in the
[gateway notes of homeassistant-CenteroHome](https://github.com/riptide94/homeassistant-CenteroHome/blob/main/doc/elero-gateway-requests.md)).
The documentation of the Transmitter Stick, however, lists only up, down, stop,
intermediate and ventilation (tilt), and the radio command for the quiet drive
is not known, so the integration cannot send it. Where a motor lets you switch
the quiet mode on in the motor itself (see its manual), it applies to every
command, also from the stick. See also
[#53](https://github.com/W00D00/home-assistant-elero/issues/53).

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
  `undefined` are no longer used as entity state; the raw Elero state is shown
  by the [Elero state sensor](#elero-state-sensor) (the `elero_state` attribute
  is deprecated and will be removed in 5.0.0).
- The device classes are more specific (see [Controlling a cover](#controlling-a-cover));
  before, everything except rolling doors was `window`.
- The `ELERO_DEVICE` / `ELERO_SERIAL_NUMBER` environment variables are no longer
  read; select the port in the UI instead.

Pre-release builds of 4.0.0 stored covers and groups as config subentries with a
device per cover. They are migrated automatically: covers and groups move to the
options, and the name and area given to a cover device are kept.

Version 4.10.0 stores every cover, group and light as a config subentry again,
so its device page has a ⚙ for its settings. Entries of earlier 4.x versions are
migrated automatically on the first start: devices and entities move to their
subentry, entity IDs, names, areas and all cover settings are kept.

Version 4.11.0 removes the polling interval setting (*Configure*); the interval
is 60 seconds again for everyone, and a value set before is dropped
automatically. See [Polling interval](#4-polling-interval).

Version 4.0.0 put all covers and groups on the transmitter device, so their names
started with *Elero*. From 4.1.0 on every cover and group has its own device again.
The move runs once, when Home Assistant migrates the config entry on the first start
of the new version (since 4.14.0; before, it was checked at every start).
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
Enable debug logging*) and the [diagnostics](#diagnostics) file.

Pull requests are welcome. For a larger change, please open an issue first so we can
discuss it. Keep a pull request to one topic, and squash "fix typo" style commits.

## Translations

The texts of the setup screens, the cover, group and light forms, the repair notices, the error messages and the
*Elero state* sensor are translated. Shipped languages: English, German, French
and Hungarian. Home Assistant picks the language of
the user's profile; strings that are missing in a translation are shown in English.

To add or complete a language:

1. Copy `custom_components/elero/translations/en.json` to `<language>.json` in the
   same folder, using the Home Assistant language code, e.g. `nl.json`, `it.json`
   or `pt-BR.json`.
2. Translate only the values (the text after the colon). Keep the keys, the
   structure and the placeholders in braces, such as `{serial_number}`,
   `{device_path}`, `{channel}`, `{domain}` and `{problems}`, unchanged.
   Markdown like `` `{domain}:` `` should stay as well.
3. You may leave out strings you do not want to translate; they fall back to
   English.
4. Run the tests (see [Development](#development)). `tests/test_translations.py`
   checks every translation: no unknown keys, no empty strings and the same
   placeholders as in English. To require a complete translation, add its file
   name to `COMPLETE` in that test.
5. Restart Home Assistant (translations are loaded at startup) and open a pull
   request.

When a text in `en.json` changes or a new one is added, the other translations
should be updated in the same pull request if possible.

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
  and YAML import (version 4.0.0), hassfest and HACS fixes, settings on the
  device page of every cover, group and light and tilt that follows the cover's
  positions (version 4.10.0)
- [dfigus](https://github.com/dfigus): Home Assistant compatibility fixes, HACS
  folder layout
- [matrixx567](https://github.com/matrixx567): remote transmitter with ser2net,
  Home Assistant 2023.5 fix, light platform for switching and dimming receivers
  (version 4.6.0)
- [caco3](https://github.com/caco3): README improvements
- [deimosfr](https://github.com/deimosfr): device path support
- [tinkerdudeno1](https://github.com/tinkerdudeno1): transmitter configuration via
  environment variables
- [frenck](https://github.com/frenck): brand assets
- [markoberholzer-es](https://github.com/markoberholzer-es) (Mark Oberholzer):
  [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async),
  the source of the fast polling while a cover moves, of one polling cycle per
  transmitter (a coordinator per stick, version 4.12.0), of the command priority
  and of the French translation
- [BayerSe](https://github.com/BayerSe): longer polling interval
- Aleardo, pazzotranquillo and smhswiss (users of the
  [Home Assistant community forum](https://community.home-assistant.io/t/elero-usb-transmitter-to-control-elero-and-weinor-products/52740)):
  their reports led to the warning about channels not taught to the stick
  (version 4.8.0)
- andy-online (Andy, user of the
  [Home Assistant community forum](https://community.home-assistant.io/t/more-buttons-in-gui-to-control-a-shutter-intermediate-ventilation-percent/167382)):
  asked for ventilation and intermediate buttons on dashboards and with Alexa,
  which led to the position buttons (version 4.9.0)
- [u20p17](https://github.com/u20p17): suggested learning the travel times
  automatically, after the calibration of Shelly cover devices
  ([#83](https://github.com/W00D00/home-assistant-elero/issues/83), version 4.17.0)
- [hf31](https://github.com/hf31): asked for awnings that show the top end
  position as closed, which led to the inverted direction setting
  ([#88](https://github.com/W00D00/home-assistant-elero/issues/88), version 4.18.0),
  and tested the lights with a Weinor dimmer, which led to the dim hold time
  ([#87](https://github.com/W00D00/home-assistant-elero/issues/87), version 4.20.0)
- [Ric3200](https://github.com/Ric3200): measured and analysed the overshoot of
  the time based *Set position*, which led to the timing fixes, the timing
  debug log and the midpoint per direction
  ([#90](https://github.com/W00D00/home-assistant-elero/issues/90), version 4.19.0),
  found the overshoot after a lost answer (version 4.20.1) and the late STOP
  after a retried status query (version 4.20.2)
- [soylentgreen17](https://github.com/soylentgreen17): reported and solved
  covers that stayed unavailable because of an old pairing in the stick, which
  led to the FAQ answer about it
  ([#92](https://github.com/W00D00/home-assistant-elero/issues/92), version 4.19.1)
- [MatzeAb](https://github.com/MatzeAb): reported which states a Weinor LED
  dimmer sends and that the two brightness effects had misleading names, tested
  the fix and found out how to store the levels with the remote
  ([#98](https://github.com/W00D00/home-assistant-elero/issues/98), version 4.20.3)
