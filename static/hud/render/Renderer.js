// Abstract rendering contract. A future ThreeJsRenderer/WebXR renderer
// implements the same drawFrame(sceneState) call — GestureEngine and
// InteractionManager never import a rendering API directly, so swapping the
// renderer never touches tracking/gesture/interaction code.
export class Renderer {
  drawFrame(sceneState) {
    throw new Error("not implemented");
  }
}
