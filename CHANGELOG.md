# Changelog

Notable changes of each version. Newer versions are on top.

* 4.10.0 - December 2, 2026 - Every cover, Elero group and light has its settings on its own device page (⚙): they are config subentries again, added with *Add cover* / *Add Elero group* / *Add light* on the Elero page and deleted there; *Configure* only sets the polling interval. Existing entries are migrated automatically (entity IDs, names, areas and cover settings are kept). The tilt position and the tilt slider now use the ventilation and intermediate position set for the cover instead of fixed 25 / 75 %. Works from Home Assistant 2025.6; on 2026.8 and newer the migration uses the new device registry API (by @r00tat)
* 4.9.0 - December 1, 2026 - *Ventilation position* and *Intermediate position* buttons on every cover device, so the programmed positions can be called up with one press from a dashboard, a voice assistant or an automation; they are disabled by default and enabled per cover in the entity settings (requested on the [Home Assistant forum](https://community.home-assistant.io/t/more-buttons-in-gui-to-control-a-shutter-intermediate-ventilation-percent/167382) and [for Alexa](https://community.home-assistant.io/t/elero-usb-transmitter-to-control-elero-and-weinor-products/52740/119) by andy-online)
* 4.8.0 - December 1, 2026 - Covers and lights whose channel is not taught to the stick are no longer polled (an unanswered query could hold up the serial line and slow down the other covers); a repair notice lists them, and the stick is checked again every hour, so the notice clears and the cover returns without a restart once the channel is taught again (reported on the [Home Assistant forum](https://community.home-assistant.io/t/elero-usb-transmitter-to-control-elero-and-weinor-products/52740/161) by Aleardo, pazzotranquillo and smhswiss)
* 4.7.1 - December 1, 2026 - Complete Hungarian translation (setup, *Configure* menu, repair notices and the *Tilt step* action; before only the state sensor was translated); no functional changes
* 4.7.0 - December 1, 2026 - Ventilation and intermediate position (%) adjustable per cover (*Configure* → *Change cover*, defaults 25 and 75 as before), used for the shown position and the position slider; new action *Tilt step* (`elero.tilt_step`): UP or DOWN, then STOP after a short, adjustable time, to turn the slats of a venetian blind a little like a short press on the remote
* 4.6.0 - December 1, 2026 - Experimental lights: Elero switching and dimming receivers can be added as light entities (*Configure* → *Add light*), turn on = UP + button released, turn off = STOP, dimming effects for dimmers; covers are unchanged (based on the light branch of [matrixx567](https://github.com/matrixx567)'s fork, not yet tested with real hardware)
* 4.5.0 - December 1, 2026 - Commands go before status queries on the serial line (stop first, then other commands, then queries), a query waiting for the same cover is not sent twice, and a command can go between the retries of a query (idea from the command queue of [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async) by [Mark Oberholzer](https://github.com/markoberholzer-es))
* 4.4.1 - December 1, 2026 - The README describes every feature in detail (setup, *Configure* menu, polling, fast polling, cover and sensor states, repair notices) and how to add a translation; no code changes
* 4.4.0 - December 1, 2026 - French translation (based on the one in [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async) by [Mark Oberholzer](https://github.com/markoberholzer-es), completed for all current texts); a test keeps the translations in line with the English texts
* 4.3.0 - December 1, 2026 - One polling cycle per transmitter instead of one per cover, every 60 seconds by default instead of 15 (less radio traffic), adjustable with *Configure* → *Polling interval*; covers are no longer polled right after a command but 2 seconds later (ideas from [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async) by [Mark Oberholzer](https://github.com/markoberholzer-es) and the fork of [BayerSe](https://github.com/BayerSe), issues [#5](https://github.com/W00D00/home-assistant-elero/issues/5) and [#48](https://github.com/W00D00/home-assistant-elero/issues/48))
* 4.2.0 - December 1, 2026 - Moving receivers are polled every 2 seconds until they stop, so the end position shows up within seconds (idea from [home-assistant-elero-async](https://github.com/W00D00/home-assistant-elero-async) by [Mark Oberholzer](https://github.com/markoberholzer-es)); contributors listed in the README
* 4.1.0 - December 1, 2026 - An *Elero state* sensor per cover showing the raw receiver state (e.g. ventilation, intermediate, blocking), a device per cover and group connected via the transmitter, so entity names no longer start with "Elero"
* 4.0.0 - December 1, 2026 - Configuration via the UI ([r00tat](https://github.com/r00tat)) (config flow with USB discovery), covers and experimental Elero groups (one unconfirmed telegram per group command; the tested stick moves only the highest channel) managed in the options of the transmitter, one device per transmitter, automatic import of the YAML configuration, tests
* 3.3.1 - March 11, 2024 [Fix Deprecated Constant Usage](https://github.com/W00D00/home-assistant-elero/pull/45)
* 3.3 - May 12, 2023 [Using remote transmitter with ser2net](https://github.com/W00D00/home-assistant-elero/pull/40) & [Fix execution on HA2023.5.](https://github.com/W00D00/home-assistant-elero/pull/43)
* 3.2.2 - November 17, 2022 [Introduce the unique ID](https://github.com/W00D00/home-assistant-elero/pull/38)
* 3.2.1 - March 10, 2022 [Fix TypeError on HA Shutdowm](https://github.com/W00D00/home-assistant-elero/pull/36)
* 3.2.0 - March 10, 2022 [Added support for HACS](https://github.com/W00D00/home-assistant-elero/issues/23)
* 3.1.0 - March 5, 2022 [Update dependencies for pip 20.3](https://github.com/W00D00/home-assistant-elero/issues/29)
* 3.0.0 - April 23, 2021 [Update manifest.json with version.](https://github.com/W00D00/home-assistant-elero/commit/d6bce117bc26c9b4cf54b649060e8ea3a8538816)
* 3.0 - Jan 19, 2020 [Appling required HA style guideline.](https://github.com/W00D00/home-assistant-elero/commit/e50debc234091f9b16261e9f20e9d90c9604f308)
* 2.92 - Jan 05, 2020 - [Refactor the serial write/read processes to solve the group problem. Versioning.](https://github.com/W00D00/home-assistant-elero/issues/11)
* 2.91 - Jan 02, 2020 - [Serial write/read improvement.](https://github.com/W00D00/home-assistant-elero/issues/11)
* 2.9 - Dec 30, 2019 - [Serial write/read improvement.](https://github.com/W00D00/home-assistant-elero/issues/11)
* 2.8 - Dec 24, 2019 - [Define serial read and write time outs. Extend the HA states with Elero states.](https://github.com/W00D00/home-assistant-elero/issues/11)
* 2.7 - Dec 13, 2019 - [The intermediate and ventilation commands and the statuses do not match to each other.](https://github.com/W00D00/home-assistant-elero/issues/10)
* 2.6 - Dec 8, 2019 - [The ventilation/intermediate functions are mixed up correction. New position slider with all Elero commands](https://github.com/W00D00/home-assistant-elero/issues/10)
* 2.5 - Dec 5, 2019 - [Response and cover position slider handling.](https://github.com/W00D00/home-assistant-elero/issues/8)
* 2.4 - Nov 16, 2019 - 'Position' slider is usable, [Response handling improvement](https://github.com/W00D00/home-assistant-elero/issues/8)
* 2.3 - Jul 15, 2019 - `no response` handling correction
* 2.2 - Jun 27, 2019 - New `no response` handling
* 2.1 - Jun 26, 2019 - [Store the Elero channels into the transmitter object](https://github.com/W00D00/home-assistant-elero/issues/6)
* 2.0 - Jun 21, 2019 - [Discover USB devices automatically](https://github.com/W00D00/home-assistant-elero/issues/4)
* 1.6 - Mar 10, 2019 - Correction of the implementation of the intermediate, ventilation position Function
* 1.5 - Nov 25, 2018 - Upper (9-15) channel state handling correction
* 1.4 - Oct 20, 2018 - Implementation of the Ventilation/Tilt and Intermediate position
* 1.3 - Sep 28, 2018 - Different Elero device handling
* 1.2 - Jul 9, 2018 - New State system
* 1.1 - Jun 24, 2018 - Release for beta test
* 1.0 - Jun 16, 2018 - Initial release
