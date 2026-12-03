export const workstationModel = "local:workstation";

export function selectedModel(directory, preferred) {
  const options = directory?.models || [];
  if (directory?.fixedModel) return directory.defaultId;
  // Keep the choice on an existing local chat even if the server now only offers paid models.
  if (preferred === workstationModel && options.length) return preferred;
  return options.find(item => item.id === preferred || item.aliases?.includes(preferred))?.id
    ?? options.find(item => item.id === directory.defaultId)?.id
    ?? options[0]?.id;
}

export function routeModel(request, directory, fallbackId) {
  const { model, modelId, ...body } = request;
  const id = selectedModel(directory, model || modelId || fallbackId);
  return id ? { ...body, model: id } : body;
}
