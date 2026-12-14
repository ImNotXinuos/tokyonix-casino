# StandKnife asset export bridge

This utility exports the original weapon models and skin materials configured by the StandKnife project. It is an intermediate asset package, not a substitute model pack.

## Export
1. Open the original StandKnife Unity project in Unity 2019.4.21f1.
2. Copy `StandKnifeAssetExporter.cs` into `Assets/Editor/` (create the folder if needed).
3. Wait for Unity to compile.
4. Choose **Tools → TOKYONIX → Export StandKnife assets**.
5. Choose an output folder and let the export finish.
6. Send the resulting folder/archive to the TOKYONIX integration workflow.

The exporter reads `Assets/Resources/PlayerController.prefab` and its serialized `PlayerController._weapons` data. It exports:
- each configured weapon renderer's actual shared mesh as OBJ;
- renderer hierarchy path and local transform;
- the weapon's ordered skin slots and their source material names/paths;
- material metadata and available base-color, normal, metallic, occlusion and emission textures.

This is deliberately scoped to weapon models and skins. It does not export inspect/attack animations, hands, gameplay code, Photon networking, or unrelated StandKnife content.

## Important
The export must be run in the original Unity project. This repository does not yet contain the generated OBJ/texture package, and the exporter has not been validated in Unity Editor in this environment. After export, the package still needs a visual check and browser conversion/integration before it can appear in TOKYONIX cases, inventory, and market.
