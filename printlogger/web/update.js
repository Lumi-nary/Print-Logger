'use strict';

const $ = id => document.getElementById(id);
const key = location.hash.slice(1) || sessionStorage.getItem('session');
if (key) sessionStorage.setItem('session', key);
history.replaceState(null, '', location.pathname);
let offer;
let notice;
let delivery;
const acceptedBuild = 'acceptedUpdateBuild';

async function requestUpdate(payload) {
  const response = await fetch('/api', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + key},
    body: JSON.stringify(payload)
  });
  if (response.status === 403) throw Error('Open Print Logger from Start to reconnect.');
  const reply = await response.json();
  if (!response.ok) throw Error(reply.error || 'The update service is unavailable.');
  return reply;
}

async function showOffer() {
  const pending = sessionStorage.getItem(acceptedBuild);
  if (pending) {
    showProgress(pending);
    return;
  }
  try {
    ({offer,notice,delivery} = await requestUpdate({action: 'updateOffer'}));
    if (notice) {
      $('updateTitle').textContent = notice.message;
      $('noticeActions').hidden = false;
      $('acknowledgeNotice').focus();
      return;
    }
    if (delivery) {
      const installer = delivery.kind === 'installer';
      $('updateTitle').textContent = delivery.name;
      $('updateStatus').textContent = installer
        ? 'IT sent this installer. Windows may ask for administrator approval.'
        : 'IT sent this file. Save a copy on this PC.';
      $('receiveDelivery').textContent = installer ? 'Run installer' : 'Save file';
      $('deliveryActions').hidden = false;
      return;
    }
    if (!offer) {
      $('updateTitle').textContent = 'No updates or files available';
      return;
    }
    $('updateTitle').textContent = 'New update ' + offer.version;
    for (const change of offer.changelog) {
      const line = document.createElement('li');
      line.textContent = change;
      $('changelog').append(line);
    }
    $('updateDetails').hidden = !offer.changelog.length;
    $('updateStatus').textContent = 'The update installs when printing is idle.';
    $('updateActions').hidden = false;
  } catch (error) {
    $('updateTitle').textContent = 'Update check unavailable';
    $('updateStatus').textContent = error.message;
  }
}

async function chooseDelivery(choice) {
  $('receiveDelivery').disabled = $('postponeDelivery').disabled = true;
  if (choice !== 'postpone') $('updateStatus').textContent = 'Downloading and verifying the file…';
  try {
    const result = await requestUpdate({action: 'deliveryChoice', id: delivery.id, choice});
    $('deliveryActions').hidden = true;
    if (result.received) {
      $('updateStatus').textContent = result.launched
        ? 'Installer opened. Follow the installer’s instructions.'
        : 'Saved to ' + result.path;
      $('deliveryComplete').hidden = false;
    } else {
      $('updateStatus').textContent = 'File delivery postponed for 24 hours.';
      window.close();
    }
  } catch (error) {
    $('updateStatus').textContent = error.message;
  } finally {
    $('receiveDelivery').disabled = $('postponeDelivery').disabled = false;
  }
}

async function choose(choice) {
  $('installUpdate').disabled = true;
  $('cancelUpdate').disabled = true;
  try {
    const reply = await requestUpdate({action: 'updateChoice', id: offer.id, choice});
    $('updateActions').hidden = true;
    if (reply.accepted) {
      const build = offer.build || offer.id.split(':')[0];
      sessionStorage.setItem(acceptedBuild, build);
      showProgress(build);
    } else {
      $('updateTitle').textContent = 'Update postponed';
      $('updateStatus').textContent = 'Print Logger will offer this update again in 24 hours if it is still available.';
      window.close();
    }
  } catch (error) {
    $('updateStatus').textContent = error.message;
  } finally {
    $('installUpdate').disabled = false;
    $('cancelUpdate').disabled = false;
  }
}

function showProgress(target) {
  $('updateTitle').textContent = 'Updating Print Logger';
  $('updateStatus').textContent = 'The update starts when printing is idle. Print Logger will restart automatically.';
  watchInstallation(target);
}

async function watchInstallation(target) {
  try {
    const {release, running} = await requestUpdate({action: 'installedRelease'});
    if (release >= target && running >= target) {
      $('updateTitle').textContent = 'Update complete';
      $('updateStatus').textContent = 'Print Logger is ready to use.';
      $('completeActions').hidden = false;
      $('doneUpdate').focus();
      return;
    }
  } catch {
    // Setup may briefly replace the local settings while the update is running.
  }
  setTimeout(() => watchInstallation(target), 3000);
}

$('installUpdate').onclick = () => choose('update');
$('receiveDelivery').onclick = () => chooseDelivery(delivery.kind === 'installer' ? 'run' : 'save');
$('postponeDelivery').onclick = () => chooseDelivery('postpone');
$('openDeliveryFolder').onclick = async () => {
  try {
    await requestUpdate({action: 'openDeliveryFolder', id: delivery.id});
  } catch (error) {
    $('updateStatus').textContent = error.message;
  }
};
$('cancelUpdate').onclick = () => choose('cancel');
$('doneUpdate').onclick = () => {
  sessionStorage.removeItem(acceptedBuild);
  window.close();
};
$('acknowledgeNotice').onclick = async () => {
  const button = $('acknowledgeNotice');
  button.disabled = true;
  try {
    await requestUpdate({action: 'acknowledgeNotice', id: notice.id});
    $('noticeActions').hidden = true;
    $('updateStatus').textContent = 'Response recorded.';
    window.close();
  } catch (error) {
    $('updateStatus').textContent = error.message;
  } finally {
    button.disabled = false;
  }
};
showOffer();
