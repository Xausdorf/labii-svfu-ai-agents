export function selectedModel(directory, preferred) {
  const options = directory?.models || [];
  return options.find(item => item.id === preferred)?.id
    ?? options.find(item => item.id === directory.defaultId)?.id
    ?? options[0]?.id;
}

export function routeModel(request, directory, fallbackId) {
  const { model, modelId, ...body } = request;
  const id = selectedModel(directory, model || modelId || fallbackId);
  return id ? { ...body, model: id } : body;
}
