import { useState } from 'react';
import { MenuBar } from './components/MenuBar';
import { Sidebar } from './components/Sidebar';
import { CodeEditor } from './components/CodeEditor';
import { PDFPreview } from './components/PDFPreview';

export default function App() {
  const [activeTab, setActiveTab] = useState<'code' | 'visual'>('code');

  return (
    <div className="h-screen flex flex-col bg-white">
      <MenuBar />
      
      <div className="flex-1 flex overflow-hidden">
        {/* Sidebar */}
        <div className="w-64 flex-shrink-0">
          <Sidebar />
        </div>
        
        {/* Main Content Area */}
        <div className="flex-1 flex">
          {/* Code Editor */}
          <div className="flex-1 flex flex-col border-r border-gray-200">
            {/* Editor Mode Toggle */}
            <div className="border-b border-gray-200 px-4 py-2 bg-gray-50">
              <div className="flex space-x-1">
                <button
                  onClick={() => setActiveTab('code')}
                  className={`px-3 py-1 rounded text-sm transition-colors ${
                    activeTab === 'code'
                      ? 'bg-[#2262c6] text-white'
                      : 'bg-white text-gray-600 hover:bg-gray-100'
                  }`}
                >
                  Code Editor
                </button>
                <button
                  onClick={() => setActiveTab('visual')}
                  className={`px-3 py-1 rounded text-sm transition-colors ${
                    activeTab === 'visual'
                      ? 'bg-[#2262c6] text-white'
                      : 'bg-white text-gray-600 hover:bg-gray-100'
                  }`}
                >
                  Visual Editor
                </button>
              </div>
            </div>
            
            <CodeEditor />
          </div>
          
          {/* PDF Preview */}
          <div className="w-96 flex-shrink-0">
            <PDFPreview />
          </div>
        </div>
      </div>
    </div>
  );
}