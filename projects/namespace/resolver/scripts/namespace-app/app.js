const output = document.querySelector('output');
const statusPanel = document.querySelector('section');
document.querySelector('form').onsubmit = async event => {
  event.preventDefault();
  statusPanel.hidden = true;
  output.textContent = '正在核验…';
  try {
    const response = await fetch('resolve', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-App-Request': '1'},
      body: JSON.stringify({name: document.querySelector('#name').value, kind: 'A'})
    });
    if (!response.ok) throw Error();
    const result = await response.json();
    if (result.resolution !== 'verified' || result.peer_authentication !== 'unverified'
        || result.connection !== 'unavailable') throw Error();
    statusPanel.querySelector('code').textContent = result.address_evidence.sha256;
    statusPanel.hidden = false;
    output.textContent = result.value + ' · H' + result.height + ' 委派与记录证明已通过';
  } catch {
    output.textContent = '无法核验本机记录';
  }
};
