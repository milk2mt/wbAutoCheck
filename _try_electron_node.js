// Try ELECTRON_RUN_AS_NODE approach - check if we can load native modules
try {
  const path = require('path');
  const appPath = 'E:/Program Files/WorkBuddy/WorkBuddy.exe';
  console.log('Checking WorkBuddy app path...');
  
  // Check for .asar file
  const fs = require('fs');
  const appDir = 'E:/Program Files/WorkBuddy/resources';
  if (fs.existsSync(appDir)) {
    const files = fs.readdirSync(appDir);
    console.log('Resources dir contains:', files.join(', '));
  }
  
  // Check for native modules
  const modulesDir = 'E:/Program Files/WorkBuddy/resources/app';
  if (fs.existsSync(modulesDir)) {
    console.log('app dir exists');
    // Look for native .node files
    function findNative(dir) {
      const items = fs.readdirSync(dir);
      for (const item of items) {
        const full = path.join(dir, item);
        const stat = fs.statSync(full);
        if (stat.isDirectory()) {
          findNative(full);
        } else if (item.endsWith('.node')) {
          console.log('Found native module:', full);
        }
      }
    }
    findNative(modulesDir);
  }
} catch(e) {
  console.log('Error:', e.message);
}
