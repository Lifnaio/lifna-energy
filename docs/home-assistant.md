# lifnaEnergy in Home Assistant

lifnaEnergy runs as a Home Assistant add-on: the whole app, in the Home
Assistant sidebar and the Home Assistant mobile app, with its data stored on the
Home Assistant machine. It works on Home Assistant Green and other Home Assistant
OS or Supervised installs (64-bit ARM or x86).

## Install

1. In Home Assistant open **Settings → Apps** and the store (older versions call
   these **Add-ons → Add-on Store**).
2. Open the **⋮** menu, choose **Repositories**, add
   `https://github.com/Lifnaio/lifna-energy` and close the dialog.
3. Find **lifnaEnergy** in the store and choose **Install**. Home Assistant builds
   it on the device; the first build takes a while (often 10 to 20 minutes on a
   Home Assistant Green).
4. Turn on **Show in sidebar** and choose **Start**.
5. Open **lifnaEnergy** from the sidebar. Home Assistant administrators are signed
   in automatically with their Home Assistant login. This is a new, local
   installation: it does not share data or accounts with a cloud instance.
6. In lifnaEnergy go to **Settings → Integrations** and connect what you have:
   GivEnergy (no setup if GivTCP runs in Home Assistant), Vaillant, Meross and Octopus.

## How it runs

* Home Assistant's ingress serves the app at a path inside Home Assistant, so no
  port is opened on your network. Home Assistant decides who can open the panel.
* Signing in: when a Home Assistant administrator opens the panel, lifnaEnergy
  links them to the installation's owner account (creating it if there is none)
  and signs them in. It trusts the user headers only from the Supervisor's ingress
  proxy (172.30.32.2), which removes any such headers a browser sends. Other Home
  Assistant users see the normal sign-in form. Signing out lasts until the panel
  is next opened.
* The database (`lifna_energy.db`) and the key that encrypts saved logins
  (`credentials.key`) are in the add-on's `/data` folder, which Home Assistant
  includes in its backups. Keep backups private: they contain the encrypted logins
  and the key.
* Vaillant, Meross and Octopus still use their own cloud services from the
  add-on. GivEnergy is read locally through GivTCP.
* Plugins enabled in the add-on: Vaillant, Meross and GivEnergy. Octopus and
  Open-Meteo are built in.

* Home Assistant stops the app briefly while it backs it up, so the backup holds a
  complete copy of the database. When this is your only copy, turn on automatic
  backups in Home Assistant and keep one somewhere other than the device.
* Away from home, open it through the Home Assistant app with Home Assistant Cloud
  or a VPN.

## Options

On the app's **Configuration** tab (restart it after a change):

| Option | Default | What it does |
| --- | --- | --- |
| Allow battery control | off | Lets lifnaEnergy send battery commands to GivTCP. Battery control must also be turned on under **Comfort**. |
| Use the new optimiser for the battery | off | Same as `OPTIMISER_V2_LIVE`. |
| Energy assistant, Anthropic API key, Assistant model | off | Same as `ASSISTANT_ENABLED`, `ANTHROPIC_API_KEY` and `ASSISTANT_MODEL`. |
| GivTCP REST API key | empty | Only if GivTCP has one set. |

Battery commands go straight to GivTCP. While the app is paired with a cloud
account the cloud controls the battery and this copy never does, so there is only
ever one controller.

## Moving from the cloud to Home Assistant

This copies a cloud household (history, settings, notes, integrations and their
logins) into the Home Assistant app, which then runs on its own.

1. Update both copies: the cloud app, and lifnaEnergy in Home Assistant to 0.2.0
   or later.
2. In the cloud app open **Settings → Move to Home Assistant** and choose **Create
   move code**. It works once, within two hours. It gives access to the whole
   account, logins included, so don't share it.
3. In Home Assistant open lifnaEnergy, go to **Settings → Move from the cloud**,
   paste the code and choose **Move everything here**.
4. Set the options above. The assistant's key and the battery permission were
   settings of the cloud server, so they are not copied.
5. Turn on battery control again under **Comfort**. It always starts off after a
   move; the inverter keeps its last charge slot meanwhile.
6. Check the app for a few days, then delete the cloud app and its database.

Nothing changes until all the history has arrived, so a move that stops can be
started again with the same code. After the switch the cloud copy keeps its data
but stops reading providers and controlling the battery. To go back, pair again
with a new pairing code from the cloud app and turn its integrations back on.

## Sending readings to a cloud lifnaEnergy

A cloud lifnaEnergy can't reach your home network, so it can't read GivEnergy
through GivTCP. lifnaEnergy in Home Assistant can send those readings to it
instead. It sends them over HTTPS once a minute and nothing is opened on your router.

1. In the cloud app, open **Settings** and choose **Create pairing code** under
   **Home Assistant**. Copy the code (shown once). It contains the cloud address.
2. Open lifnaEnergy in Home Assistant. On a new install the first screen is
   **Pair with your cloud account**: paste the code and choose **Pair and finish**.
   This turns on GivEnergy from the GivTCP sensors and skips the weather and
   Octopus setup, which stay in the cloud app. (On an install that is already set
   up, paste it under **Send readings to the cloud** in Settings.) Choose **Set up
   this copy on its own instead** for a full local setup.
3. Lifna in Home Assistant then shows your cloud account's dashboard. It reads it
   from the cloud with the pairing code, so changes are made in the cloud app.
   Its Settings only shows the pairing, a switch to pause sending, and whether
   GivEnergy is reading GivTCP.
4. The cloud app's GivEnergy page then shows **Connected through Home Assistant**
   with the latest readings, and its dashboards use them.

Only the readings are sent. Logins stay in Home Assistant. The pairing code also
lets the Home Assistant app read (not change) the paired cloud account, so treat
it like a password. The cloud stores the
code only as a hash and accepts readings only for GivEnergy and only for the
account that created the code. Creating a new code or choosing **Unpair** stops
the old code from working. If the cloud can't be reached, readings wait in Home
Assistant and are sent once it can be reached again (up to 2,000 per minute).

## Updating

The add-on builds from the `main` branch of this repository (`LIFNA_REF` in
`homeassistant/lifna_energy/Dockerfile`). Home Assistant offers an update when the
add-on's version in `config.yaml` goes up; you can also rebuild it from its page.
Database migrations run on start.
