import { catalog } from './api.js';
import { loadDishes } from './dishes.js';
import { renderAccountBar } from './nav.js';
import { initReservation } from './reservation.js';
import { sortRestaurants, themeAt } from './theme.js';
import { WEEKDAYS, nowInZoneLocal, shortTime, weekdayOfLocal } from './time.js';

const $ = (id) => document.getElementById(id);

function renderHours(restaurant) {
  const list = $('hours-list');
  if (!list) return;
  const hours = Array.isArray(restaurant.hours) ? restaurant.hours : [];
  if (!hours.length) return list.remove();
  const today = weekdayOfLocal(nowInZoneLocal(restaurant.timezone));
  const rows = WEEKDAYS.map((name, day) => {
    const h = hours.find((x) => x.weekday === day);
    const li = document.createElement('li');
    if (day === today) li.className = 'is-today';
    const label = document.createElement('span');
    label.textContent = name;
    const value = document.createElement('span');
    value.textContent = h ? `${shortTime(h.opens)} – ${shortTime(h.closes)}` : 'выходной';
    li.append(label, value);
    return li;
  });
  list.replaceChildren(...rows);
}

function render(restaurant, index) {
  document.body.classList.remove('theme-roma', 'theme-firenze');
  document.body.classList.add(themeAt(index));
  document.title = restaurant.name;
  $('restaurant-name').textContent = restaurant.name;
  $('about-name').textContent = restaurant.name;
  $('about-description').textContent =
    `Ждём вас в ресторане ${restaurant.name}: ${restaurant.city}, ${restaurant.address}. ` +
    'Забронируйте столик онлайн, подтверждение придёт на вашу почту.';
  $('contact-address').textContent = `Адрес: ${restaurant.city}, ${restaurant.address}`;
  renderHours(restaurant);
  loadDishes($('dishes-list'));
  initReservation(restaurant);
}

async function init() {
  renderAccountBar();
  const state = $('state');
  const id = new URLSearchParams(window.location.search).get('id');
  try {
    const restaurants = sortRestaurants(await catalog.listRestaurants());
    const index = restaurants.findIndex((restaurant) => restaurant.id === id);
    if (index === -1) {
      state.textContent = 'Ресторан не найден или временно недоступен.';
      const link = document.createElement('a');
      link.href = 'index.html';
      link.className = 'reserve-button';
      link.textContent = 'ко всем ресторанам';
      state.append(link);
      return;
    }
    state.hidden = true;
    $('restaurant').hidden = false;
    render(restaurants[index], index);
  } catch (err) {
    console.error('Ошибка загрузки ресторана:', err);
    state.textContent = err?.detail ?? 'Не удалось загрузить ресторан';
    const retry = Object.assign(document.createElement('button'), {
      type: 'button',
      className: 'reserve-button',
      textContent: 'повторить'
    });
    retry.addEventListener('click', () => window.location.reload());
    state.append(retry);
  }
}

init();