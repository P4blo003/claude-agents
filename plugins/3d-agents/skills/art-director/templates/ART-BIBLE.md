# Biblia de arte

Status: DRAFT  <!-- DRAFT → PROPOSED → APPROVED en el gate G1 (solo el usuario aprueba) -->
Última actualización:

> La parte técnica (presupuestos, nombres, exportación) está en `pipeline.json` y la aplica la auditoría.
> Aquí va lo que una máquina no puede medir: el estilo y las reglas de lectura visual.

## Juego

- Título / género: RPG 3D
- Cámara principal: <!-- tercera persona, isométrica, primera persona… y distancia típica al personaje -->
- Plataformas objetivo: <!-- PC, consola, móvil — decide el preset de pipeline.json -->
- Motor: Unity <!-- versión --> con URP

## Estilo visual

- Referencias (con enlace o fichero en refs/):
- Formas y proporciones: <!-- estilizado/realista, exageración de siluetas, proporción de cabezas del personaje -->
- Paleta y valores:
- Nivel de detalle modelado frente a textura: <!-- qué se modela y qué va al normal map -->
- Desgaste y narrativa de superficies:

## Escala y medidas

- 1 unidad de Blender = 1 metro. Personaje de referencia: 1,8 m.
- Rejilla de kits modulares: <!-- p. ej. 1 m / 2 m / 4 m; altura de planta 4 m; puertas 1,2 × 2,4 m -->
- Pivotes: <!-- props: base centrada; módulos: esquina de la rejilla; armas: empuñadura -->

## Materiales (URP Lit)

- Flujo: metálico. Mapas: `_BaseMap` (sRGB), `_MetallicSmoothness` (R metal, A smoothness), `_Normal` (OpenGL, Y+), `_Occlusion`, `_Emission`.
- Trim sheets y atlas compartidos: <!-- art/kits/… -->
- Texel density objetivo: ver `pipeline.json` (por clase).

## Personajes

- Pose de rig: <!-- T-pose o A-pose -->
- Huesos de deformación con nombres Humanoid de Unity (Hips, Spine, Chest…).
- Cara: <!-- blendshapes (qué set) o huesos -->
- Ropa y pelo: <!-- mallas separadas, hair cards, límites de capas -->

## Animación

- FPS: ver `pipeline.json`. Root motion: <!-- sí/no y para qué clips -->
- Nombres de clips: `Personaje_Accion_Variante` (p. ej. `Knight_Attack_Heavy`).
- Lista base de clips por personaje: <!-- Idle, Walk, Run, Attack_Light, Attack_Heavy, Hit, Death… -->

## Excepciones aprobadas

<!-- Cualquier desviación del pipeline o de esta biblia, con su D-NNN. -->
