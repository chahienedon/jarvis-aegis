"""Analyze UI issues in index.html."""
import re

with open('D:/Jarvis/aegis/console/index.html', 'r', encoding='utf-8') as f:
    content = f.read()

# Look for view structure
views = re.findall(r'id="(view-[^"]+)"', content)
print('Views:', views)
print(f'Total views: {len(views)}')

# Check for scroll container
scrolls = re.findall(r'id="([^"]*scroll[^"]*)"', content)
print('Scroll containers:', scrolls)

# Check for ECC elements
ecc_elements = re.findall(r'id="(ecc-[^"]+)"', content)
print('ECC elements:', ecc_elements)

# Check for model selector
model_selectors = re.findall(r'id="([^"]*model[^"]*)"', content, re.IGNORECASE)
print('Model selectors:', model_selectors)

# Check for history elements
hist_elements = re.findall(r'id="([^"]*hist[^"]*)"', content, re.IGNORECASE)
print('History elements:', hist_elements)

# Check for view switching
showview_calls = content.count('showView(')
print(f'showView calls: {showview_calls}')

# Check for missing elements - find null checks and element lookups
null_checks = content.count('?.')
print(f'Optional chaining uses: {null_checks}')

# Check for views that hide overflow
overflow_hidden = len(re.findall(r'overflow:hidden', content))
overflow_auto = len(re.findall(r'overflow:auto', content))
overflow_scroll = len(re.findall(r'overflow:scroll', content))
print(f'overflow:hidden: {overflow_hidden}')
print(f'overflow:auto: {overflow_auto}')
print(f'overflow:scroll: {overflow_scroll}')

# Check for fixed height elements that might cause issues
fixed_heights = re.findall(r'height:(\d+px)', content)
print(f'Fixed heights found: {len(fixed_heights)}')

# Check for ECC functions
ecc_funcs = re.findall(r'function (ecc\w*|loadEcc\w*)', content, re.IGNORECASE)
print(f'ECC functions: {ecc_funcs}')

# Check for model loading functions
model_funcs = re.findall(r'function (\w*model\w*|\w*provider\w*|\w*server\w*)', content, re.IGNORECASE)
print(f'Model/provider functions: {set(model_funcs)}')
