const product = document.getElementById('product');
const gallery = document.getElementById('gallery');
const defaultProduct = [...product.options].find(
  ({value}) => value === 'mylibrary-117-silky-half-tee-melange-gray'
) ?? product.options[0];

function showProduct() {
  const requested = location.hash.slice(1);
  const option = [...product.options].find(({value}) => value === requested) ?? defaultProduct;
  product.value = option.value;
  gallery.replaceChildren(document.getElementById('product-' + option.value).content.cloneNode(true));
  window.scrollTo(0, 0);
}

product.addEventListener('change', () => {
  location.hash = product.value;
});
window.addEventListener('hashchange', showProduct);
showProduct();
