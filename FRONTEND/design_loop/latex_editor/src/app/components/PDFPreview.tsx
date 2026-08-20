import { 
  RotateCcw, 
  ChevronDown, 
  FileDown, 
  Download, 
  ChevronUp, 
  ChevronLeft, 
  ChevronRight,
  Minus,
  Plus
} from 'lucide-react';

export function PDFPreview() {
  return (
    <div className="h-full bg-white flex flex-col">
      {/* PDF Toolbar */}
      <div className="border-b border-gray-200 p-2 bg-gray-50">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <button className="flex items-center space-x-2 px-3 py-1 bg-[#2262c6] hover:bg-[#1e56b0] text-white text-sm rounded transition-colors">
              <RotateCcw className="w-4 h-4" />
              <span>Recompile</span>
            </button>
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <ChevronDown className="w-4 h-4" />
            </button>
          </div>
          
          <div className="flex items-center space-x-1">
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <FileDown className="w-4 h-4" />
            </button>
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Download className="w-4 h-4" />
            </button>
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <ChevronUp className="w-4 h-4" />
            </button>
          </div>
        </div>
        
        {/* PDF Navigation Controls */}
        <div className="flex items-center justify-between mt-2">
          <div className="flex items-center space-x-2">
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <ChevronLeft className="w-4 h-4" />
            </button>
            
            <div className="flex items-center space-x-1">
              <input 
                type="text" 
                value="1" 
                className="w-12 h-8 text-center text-xs border border-gray-300 rounded"
                readOnly
              />
              <span className="text-xs text-gray-500">/ 1</span>
            </div>
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
          
          <div className="flex items-center space-x-1">
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Minus className="w-4 h-4" />
            </button>
            
            <button className="flex items-center space-x-1 px-2 py-1 text-xs hover:bg-gray-200 rounded transition-colors">
              <span>75%</span>
              <ChevronDown className="w-3 h-3" />
            </button>
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-200 rounded transition-colors">
              <Plus className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>
      
      {/* PDF Preview Area */}
      <div className="flex-1 bg-gray-100 p-4 overflow-auto">
        <div className="bg-white shadow-lg mx-auto" style={{ width: '210mm', minHeight: '297mm' }}>
          <div className="p-12">
            <div className="text-center mb-8">
              <h1 className="text-2xl font-bold mb-4">Your Document Title</h1>
              <p className="text-lg">Your Name</p>
              <p className="text-base text-gray-600">August 5, 2025</p>
            </div>
            
            <div className="space-y-6">
              <div>
                <h2 className="text-xl font-semibold mb-3">1. Introduction</h2>
                <p className="text-justify leading-relaxed">
                  Welcome! Introduce the broader context by describing the current state of research and why the topic is important. 
                  Highlight a tangible limitation or gap in the literature—something that existing studies have overlooked or under-addressed—to 
                  justify the need for your investigation.
                </p>
              </div>
              
              <div>
                <h3 className="text-lg font-medium mb-2">1.1. Research Question</h3>
                <p className="text-justify leading-relaxed">
                  Clearly present your study's aims and research questions, outlining your objectives and methods; highlight the key findings, 
                  and underscore the main implications—all in one self-contained paragraph.
                </p>
              </div>
              
              <div>
                <h2 className="text-xl font-semibold mb-3">2. Methods</h2>
                <p className="text-justify leading-relaxed">
                  Describe your methodology here.
                </p>
              </div>
              
              <div>
                <h2 className="text-xl font-semibold mb-3">3. Results</h2>
                <p className="text-justify leading-relaxed">
                  Present your findings here.
                </p>
              </div>
              
              <div>
                <h2 className="text-xl font-semibold mb-3">4. Conclusion</h2>
                <p className="text-justify leading-relaxed">
                  Summarize your work and its implications.
                </p>
              </div>
            </div>
          </div>
        </div>
        
        {/* Page indicator */}
        <div className="text-center mt-4">
          <span className="bg-gray-800 text-white px-2 py-1 rounded text-sm">1</span>
        </div>
      </div>
    </div>
  );
}