# Changelog

## 1.10.1 — 2027-01-01

- **Fixed: the hail size could be missing for five minutes.** When MeteoSwiss had published the hail probability of a radar picture but not yet its hail size, the size stayed unknown until the next picture. It is now fetched once more a minute later. The alarm itself is not delayed.
- Fixed: an unexpected answer of the MeteoSwiss catalogue is treated like an unreachable source, not as an unknown error.

## 1.10.0 — 2026-12-31

- **The blinds blueprint tells you when a blind is not up.** Some minutes after the alarm it looks at the blinds and runs steps of your own, a notification for example, when one is still down, stuck half-way or not reachable. The names are in the variable `blinds_not_up`. Without steps of your own nothing changes. To get it, import the blueprint again (**Settings → Automations & scenes → Blueprints**, three-dot menu, **Re-import blueprint**).
- The logo now comes in the two sizes Home Assistant expects.

## 1.9.0 — 2026-12-27

- **Fixed: the all-clear of the blinds blueprint was missed when the alarm ended while Home Assistant was down.** Your all-clear actions, a notification for example, now run after the start and the hold time. The blinds themselves stay up in that case, as before: their stored positions do not survive a restart. The same goes for an all-clear whose hold time was cut short by reloading the automations; there the positions are still known and restored.
- The alarm sensor has two new attributes, `last_alarm` and `last_alarm_ended`, which survive a restart. An end that came while Home Assistant was down is the moment the source was first read again.
- To get the fix, import the blueprint again (**Settings → Automations & scenes → Blueprints**, three-dot menu, **Re-import blueprint**).

## 1.8.5 — 2026-12-24

- **Quality scale: Platinum.** The whole code is typed and checked by mypy in strict mode on every push (the last open rule, `strict-typing`). Nothing changes in what the integration does: entities, ids, attributes and settings are as before.

## 1.8.4 — 2026-12-22

- **Fixed: no hail signal for up to ten minutes when Home Assistant started before the internet was back**, after a power cut for example. The entry now loads at once and polls at its usual interval.
- **Fixed: a radar failure counted as "no hail".** When a radar product holds no data for your radius, the alarm is now *unknown* instead of *off*, so the blinds are not lowered.
- **Fixed in the blueprint "raise blinds on hail alarm":** the blinds stayed down when the alarm was already on at the start of Home Assistant; a new alarm waited until your own steps of the last one were finished; one failing blind kept the notification from being sent. Steps still waiting are now stopped by the next alarm or all-clear. Import the blueprint again to get the changes (blueprint page → menu → *Re-import blueprint*).

## 1.8.3 — 2026-12-17

- **Fixed: after a restart during a fault of the VKF service the hail signal could return up to ten minutes late.** When the service denies the device or the daily quota is used up, the entry now loads with unavailable entities and polls every two minutes as usual. Before, Home Assistant retried the setup at growing intervals.
- **Fixed in the blueprint "raise blinds on hail alarm": the blinds stayed up when the source failed during an alarm** and came back without hail. They are now restored after the hold time. Import the blueprint again to get the change (blueprint page → menu → *Re-import blueprint*).
- An interface id that does not fit the serial is now named as such in the setup form, instead of "unexpected answer".

## 1.8.2 — 2026-12-17

- **Fixed: the VKF signal stopped until you entered the serial again** ([#3](https://github.com/prusuino/ha_swiss_hail_protection/issues/3), reported by @redneckdba). A single "device not found" answer from the VKF service ended the polling for good, and with it the hail warning. Now the integration keeps polling every two minutes and recovers on its own as soon as the service answers normally, also after a restart during such a fault. If you use the VKF signal, please update.
- Home Assistant asks for a new serial only when the service has denied the device for six hours at a stretch, and withdraws the question if the service accepts it again.
- A notice under *Settings → Repairs* tells you after three such answers in a row that there is no VKF warning at the moment.

## 1.8.1 — 2026-12-15

- **README rewritten.** Short highlights at the top, the features as chapters of their own before the installation, then automations and troubleshooting. All links are full links, so they also work where the README is shown outside GitHub.
- Nothing changes in how the integration works.

## 1.8.0 — 2026-12-01

- **Quality scale: Gold.** The entity names now come from Home Assistant's translation files (German, English, French and Italian) instead of the integration's own list, and the messages for a failed update or a failed start (VKF service unreachable, daily quota exhausted, device serial no longer recognised, no current radar product, radar data unreadable) are translated into the same four languages. The icons were already in `icons.json`. The manifest declares the **gold** tier.
- **What you notice: nothing.** Friendly names read as before, with the device name in front (*Hail Radar MeteoSwiss (Radius 10 km) Hail Probability*); entity ids, values, attributes and history are unchanged, and a name you set yourself is kept. No entity is disabled by default, for new installations as for existing ones.

## 1.7.1 — 2026-11-30

- **The dashboard updates itself.** The dashboard strategy file is now served so that the browser asks Home Assistant on every page load whether it has changed, and gets a short "not modified" until an update of the integration brings a new one. A new version so arrives on its own. The resource URL needs no `?v=…`; existing resource entries keep working.

## 1.7.0 — 2026-11-29

- **Quality scale Silver.** The test suite now covers the whole integration (VKF client, download and evaluation of the radar products, the search for renamed product files, complete entries from setup to unload, diagnostics, conditions, and two product files as MeteoSwiss published them): 99 % of statements and branches, and the test workflow fails below 95 %. The entities declare `has_entity_name` and `PARALLEL_UPDATES`; the manifest declares the **silver** tier. Entity ids stay as they are. Entity names stay as they are on Home Assistant 2026.10 and newer; on an older version the device name is now put in front of the entity name.

## 1.6.2 — 2026-11-23

- **Fixed: a hail alarm that began during an outage did not fire the trigger.** While a source cannot be reached the alarm entity is unavailable, and Home Assistant ignores every change out of "unavailable". An alarm that began in that time switched the entity from unavailable to on, and *Hail alarm started* stayed silent; *Hail alarm cleared* and *VKF test alarm started* had the same gap. The triggers now compare with the state before the outage: a new alarm fires, one that was already on does not fire a second time, and *cleared* fires only when there was an alarm before. An automation that uses a plain state trigger on the alarm entity is not affected either way.
- Tests for the triggers with real automations.

## 1.6.1 — 2026-11-19

- The Home Assistant Marketplace lists the integration under *Weather & alerts → Public warnings* and *Blinds & curtains*. The repository is marked as made for Switzerland. Nothing changes in how the integration works.

## 1.6.0 — 2026-11-09

- **Version on the service card.** The integration's version now appears on its service card under Settings → Devices & services, where the entities are listed.
- **Repair notices.** An unreachable VKF or MeteoSwiss service raises a notice under Settings → Repairs after three failed refreshes, a publication gap at MeteoSwiss after about an hour; both withdraw themselves. No change to entities or configuration.

## 1.5.0 — 2026-11-09

- **Quality scale Bronze.** The integration keeps its coordinator in the config entry's runtime data, the README gained removal instructions and a quality-scale section, and the manifest declares the **bronze** tier. A test suite (VKF state codes, radar status, grid position and slot names, config flow for both sources with serial normalisation, unknown serial, duplicate, reauthentication, coverage check and reconfigure) runs on every push. No change to entities or configuration.

## 1.4.1 — 2026-11-06

- **Fixed: the diagnostics download could contain private values.** The entry's unique id went out unredacted: depending on the integration it holds the coordinates of the entry or, for a VKF entry of Swiss Hail Protection, the device serial. The text of the last error could also repeat a request URL. The unique id, the entry title and the entry's name and location fields are now redacted, and only the type of the last error is reported. If you have shared a diagnostics file from the previous version, consider it exposed.

## 1.4.0 — 2026-11-06

- **New: diagnostics download.** The entry menu under **Settings → Devices & services** offers *Download diagnostics*: the entry's configuration, what was last fetched and the current state of its entities, with coordinates, credentials and other personal values redacted and long lists cut. Attach it to an issue report.

## 1.3.1 — 2026-11-06

- Fixed: the manifest now declares the dependency on Home Assistant's `http` component, which serves the dashboard strategy file. Nothing changes at runtime (`http` is always loaded); it is what Home Assistant's manifest validation (hassfest) requires.

## 1.3.0 — 2026-11-06

- **New: triggers and conditions in the automation editor** (Home Assistant 2026.10 / 2026.11 or newer). *Hail alarm started*, *Hail alarm cleared* and *VKF test alarm started* appear in the trigger list, *Hail alarm is active* and *Hail alarm is not active* in the condition list, in all four languages. Each targets the integration's own entities, so a device or area target never picks up an unrelated safety sensor; the usual *for* and behaviour options apply. On older versions nothing changes: the entries are simply not offered.
- **New: a blueprint, *raise blinds on hail alarm*.** One-click import from the README: raises the selected covers when the alarm starts, stores their positions in a snapshot scene and restores them once the alarm has been over for a configurable hold time (default 15 minutes); a returning alarm does not overwrite the snapshot. Two action fields take your own steps for the alarm and the all-clear.
- **New: a dashboard strategy.** The integration now serves `/swiss_hail_protection_files/swiss-hail-protection-dashboard.js`, a recipe Home Assistant renders in the browser: one section per config entry with the alarm and the status, and for a MeteoSwiss radar entry the probability of hail, the hail size, the radar time and a six-hour history of the probability — generated live from your config entries, nothing is written into your dashboard configuration. Register the file once as a Lovelace resource (JavaScript module), then pick *Swiss Hail Protection* under **Settings → Dashboards → + Add dashboard**, or fill a single view of your own dashboard with `custom:swiss-hail-protection`; `title` and `max_columns` can be set under `strategy:`. The README has the details.

## 1.2.0 — 2026-11-05

- **Changed: a publication gap at MeteoSwiss no longer fails the setup.** When MeteoSwiss has published no hail product for the last 20 minutes while Home Assistant starts (it happened for several hours on 5 November), the MeteoSwiss entry used to end up as *failed to set up* and be retried. It now loads, its values are unavailable as before, a warning names the gap, and the alarm resumes with the next product. A service that cannot be reached at all is still retried the usual way.
- **Changed: the radar time sensor stays readable during a gap.** All other values of a MeteoSwiss entry go unavailable while no current product exists; the diagnostic `radar_time` sensor keeps the time of the newest product, so its age shows how long the gap is.
- **Changed: the product file names found to work are remembered.** MeteoSwiss renamed the files again on 3 and 4 November (`rl` → `tl` → `vl`); the discovery from the day's catalog entry caught it, but every start began with the stale built-in names, four misses and a catalog request. The names that worked are now kept with the config entry and used from the next start; the built-in names remain the fallback for a fresh entry.
- **Fixed: the catalog lookup was on the edge of its timeout.** The STAC catalog regularly takes about 30 seconds to answer, which was exactly the request timeout; the lookup now allows 90 seconds, and when today's catalog entry does not exist yet (right after midnight UTC) yesterday's is consulted instead of reporting a connection error.
- No changes for VKF entries, to entity ids or to the alarm logic.

## 1.1.2 — 2026-10-29

- **Privacy: the VKF device serial no longer appears in the entry title and the device name.** The serial is the service's only credential, but the title and device name were *Hail Protection VKF <serial>*, so it showed up on the integration and device pages and in any log line or diagnostics file that names the entry. Both are now just *Hail Protection VKF* (in the Home Assistant language); existing entries are renamed on the first start after the update, a device name you set yourself is kept.
- The serial field in the setup, reauthentication and reconfiguration forms is masked, and the stored serial is no longer pre-filled when you reconfigure an entry — enter it again (only the interface id is pre-filled).
- The radius check now matches the error text and the documentation: 1 to 50 km.
- Verified against a live VKF registration, including the VKF function test with a test alarm from the portal.

## 1.1.1 — 2026-10-24

- **Fix: MeteoSwiss setup failed with "The data service could not be reached"** (#1). Two causes: MeteoSwiss renamed the hail product files (suffix `vl` → `rl`, e.g. `bzc…rl.845.h5`), and the data server reports a missing file with HTTP 403 rather than 404, which the integration took for a connection problem — so the built-in file-name discovery never got a chance to run. Missing files are now recognised by either status, and the default names are the current ones; the discovery from the STAC listing remains as the fallback for the next rename. Existing MeteoSwiss entries recover on their own after the update.

## 1.1.0 — 2026-10-08

- **New: a second source, the MeteoSwiss hail radar.** When adding the integration you now choose between the VKF hail-warning signal (registered device, as before) and the open-data hail radar products of MeteoSwiss — probability of hail (POH) and maximum expected severe hail size (MESHS) on the 1 km Swiss radar composite, published every five minutes. The radar source needs no registration: you enter a location (your home by default), a radius (default 10 km, up to 50 km) and an alarm threshold (default 80 % probability of hail), and the alarm switches on while any cell within the radius reaches the threshold. Nothing about the location leaves your instance — one file covers all of Switzerland, and the evaluation runs locally.
- **Same alarm for both sources:** `binary_sensor.swiss_hail_protection_alarm_<id>` and `sensor.swiss_hail_protection_status_<id>` exist for every entry, so an automation does not care where the signal comes from, and both sources can run side by side as separate entries. The binary sensor carries a `source` attribute.
- New for MeteoSwiss entries: `sensor.swiss_hail_protection_probability_<id>` (highest POH within the radius, %, with `poh_home`, `hail_cells` and `nearest_hail_km` as attributes), `sensor.swiss_hail_protection_hail_size_<id>` (largest MESHS within the radius, mm) and the diagnostic `sensor.swiss_hail_protection_radar_time_<id>` (nominal time of the product). The status sensor gains the value `off_season` for October to March, when MeteoSwiss does not compute the products.
- The radar files are decoded with `pyfive`, a pure-Python HDF5 reader (new requirement, installed automatically together with NumPy); no HDF5 system library is needed. The newest available product is fetched by name; if MeteoSwiss ever changes the file-name pattern, the integration discovers the current one from the day's STAC listing.
- Reconfigure now covers both sources (serial and interface id, or location, radius and threshold). Reauthentication remains a VKF-only step.
- The integration's name is now *Swiss Hail Protection (VKF / MeteoSwiss)*. Entries created with 1.0.0 are treated as VKF entries; nothing to do on upgrade.

## 1.0.0 — 2026-10-08

Initial release.

- Polls the VKF hail-warning service «Hagelschutz – einfach automatisch» (REST interface of `meteo.netitservices.com`) every 120 seconds, the interval the VKF specification requires, for one registered device.
- `binary_sensor.swiss_hail_protection_alarm_<id>` (device class *safety*): `on` while the service signals hail, for a real warning and for a test alarm alike — the zero / non-zero handling the VKF specification advises. Attributes `state_code` and `test_alarm`.
- `sensor.swiss_hail_protection_status_<id>` (enum): `no_hail`, `hail` or `test_alarm`, translated in the frontend. Attribute `state_code`.
- Setup via the UI with the device serial and interface id; the service is polled once to verify them, so a wrong serial shows up in the form instead of as a failed setup. Reauthentication when the service stops recognising the serial, and reconfiguration to change serial or interface id.
- Both entities become unavailable while the service is unreachable or refuses the poll, and come back on the next successful refresh. An undocumented state code is treated as an active warning and logged once.
- The device serial is never logged: a failed request is recorded with its error type or HTTP status and the service's exception name only.
- German, English, French and Italian for the config flow, entity names and states.
