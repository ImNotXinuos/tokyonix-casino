# StandKnife asset export bridge

This is an export utility for the original StandKnife Unity project (Unity 2019.4.21f1), not a substitute asset pack.

## Export
1. Open the original StandKnife Unity project in Unity 2019.4.
2. Copy `StandKnifeAssetExporter.cs` into `Assets/Editor/` (create the folder if needed).
3. Wait for Unity to compile.
4. Choose **Tools → TOKYONIX → Export StandKnife assets**.
5. Choose an output folder and let the export finish.
6. Send the resulting folder/archive to the TOKYONIX integration workflow.

The exporter writes every discoverable Mesh as OBJ, copies material texture maps where available, and writes a JSON manifest for materials and meshes. It intentionally does not claim to resolve weapon renderer/material assignments: those relationships must be read from the original weapon GameObject hierarchy and checked before binding each skin to its exact model.

## Scope of the browser integration
The intended TOKYONIX implementation uses the exported original geometry and skin textures only. Inspect/attack animations, hands, gameplay code, Photon networking, and unrelated StandKnife content are out of scope. The final package should contain only the weapon models and their skin maps needed by the case, inventory, and market views.
