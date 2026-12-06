'use strict';
if(new URLSearchParams(location.search).get('reason')==='local'){
  document.querySelector('#title').textContent='本机协作服务未启动';
  document.querySelector('#reason').textContent='重新启动本机服务，即可继续查看这台电脑上的协作。';
}
if(new URLSearchParams(location.search).get('localOption')==='1')document.querySelector('#open-local').hidden=false;
