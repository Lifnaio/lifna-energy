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
5. Open **lifnaEnergy** from the sidebar and create your account. This is a new,
   local installation: it does not share data with a cloud instance.
6. In lifnaEnergy go to **Settings → Integrations** and connect what you have:
   GivEnergy (no setup if GivTCP runs in Home Assistant), Vaillant, Meross and Octopus.

## How it runs

* Home Assistant's ingress serves the app at a path inside Home Assistant, so no
  port is opened on your network. Home Assistant decides who can open the panel;
  lifnaEnergy still asks for its own account the first time.
* The database (`lifna_energy.db`) and the key that encrypts saved logins
  (`credentials.key`) are in the add-on's `/data` folder, which Home Assistant
  includes in its backups. Keep backups private: they contain the encrypted logins
  and the key.
* Vaillant, Meross and Octopus still use their own cloud services from the
  add-on. GivEnergy is read locally through GivTCP.
* Plugins enabled in the add-on: Vaillant, Meross and GivEnergy. Octopus and
  Open-Meteo are built in.

## Updating

The add-on builds from the `main` branch of this repository (`LIFNA_REF` in
`homeassistant/lifna_energy/build.yaml`). To update, rebuild the add-on from its
page in Home Assistant. Database migrations run on start.
