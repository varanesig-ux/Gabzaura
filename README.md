# Gabzaura

Gabzaura is a personal, non-commercial launcher for Minecraft: Java Edition.

Features:
- Installs and launches any Java Edition version (list downloaded from Mojang)
- Optional Fabric and Forge loaders
- Browse and install mods, resource packs and shaders from Modrinth
- Skin library with the option to upload a skin to the player's own profile

Authentication:
- Uses the standard Microsoft OAuth login in the user's web browser
- The launcher never sees or stores the user's password
- A refresh token is stored locally on the user's own computer only
- The Minecraft services API is used only to log in, launch the game
  and upload the player's own skin

Gabzaura is not affiliated with Mojang or Microsoft.

Source code: gabzaura_launcher.py
