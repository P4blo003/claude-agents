# Brief — {{NAME}}

Asset: {{ID}} · Clase: `{{CLASS}}` · Origen: {{ORIGIN}}
Status: DRAFT  <!-- DRAFT → PROPOSED → APPROVED en el gate A1 (solo el usuario aprueba) -->

## Qué es y para qué sirve en el juego

<!-- Función jugable, dónde aparece, distancia típica de cámara, cuántas instancias en pantalla. -->

## Referencias

<!-- Imágenes en refs/ o enlaces. Qué tomar de cada una. -->

## Presupuesto (de pipeline.json)

| Concepto | Límite |
|---|---|
| Triángulos LOD0 | {{TRIS_MAX}} |
| LODs | {{LODS}} (ratios {{LOD_RATIOS}}) |
| Materiales | {{MATERIALS_MAX}} |
| Textura máxima | {{TEXTURE_MAX}} px |
| Texel density | {{TEXEL}} px/m |
| UV2 de lightmap | {{UV2}} |
| Esqueleto | {{SKINNED}} |

Reparto previsto del presupuesto entre partes: <!-- p. ej. cabeza 25 %, torso 30 %… -->

## Requisitos técnicos

- Dimensiones y escala: <!-- medidas en metros; referencia 1,8 m -->
- Pivote:
- Partes separadas / sockets: <!-- p. ej. SOCKET_Hand_R, arma desmontable -->
- Reutiliza: <!-- kit, trim sheet, base mesh, rig existente -->
- Colliders: <!-- primitivas en Unity, o mallas *_Collider simplificadas -->
- Animaciones necesarias (si lleva esqueleto) y cuáles hacen bucle:

## Contenido de terceros

<!-- Poly Haven / Sketchfab / generado con IA: solo con confirmación y registrado con `art-asset license`. -->

## Justificación de avisos de auditoría

<!-- Cada aviso (▲) que se acepte, con su motivo. Los errores (✘) no se justifican: se corrigen. -->

## Criterios de aceptación

- [ ] Silueta y proporciones aprobadas en el blockout (A2)
- [ ] Auditoría sin errores en la etapa correspondiente
- [ ] Revisión de art-reviewer sin bloqueos
- [ ] Importa en Unity con escala 1, rotación 0 y materiales URP correctos
