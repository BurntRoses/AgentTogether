const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('desktop',{
  onPreferences:fn=>ipcRenderer.on('panel:preferences',()=>fn()),
  get:()=>ipcRenderer.invoke('panel:get'),
  act:(action,value)=>ipcRenderer.invoke('panel:act',action,value),
  changed:fn=>ipcRenderer.on('panel:update',(_,data)=>fn(data))
});
