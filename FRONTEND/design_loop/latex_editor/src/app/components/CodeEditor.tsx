import { 
  Undo, 
  Redo, 
  Bold, 
  Italic, 
  MoreHorizontal,
  Settings,
  Edit3,
  ChevronDown,
  Sigma,
  Table
} from 'lucide-react';

export function CodeEditor() {
  const latexCode = `\\documentclass[11pt]{article}
\\usepackage[utf8]{inputenc}
\\usepackage[T1]{fontenc}
\\usepackage{amsmath}
\\usepackage{amsfonts}
\\usepackage{amssymb}
\\usepackage{graphicx}

\\title{Your Document Title}
\\author{Your Name}
\\date{\\today}

\\begin{document}

\\maketitle

\\section{Introduction}

Welcome! Introduce the broader context by describing the current state of research and why the topic is important. Highlight a tangible limitation or gap in the literature—something that existing studies have overlooked or under-addressed—to justify the need for your investigation.

\\subsection{Research Question}

Clearly present your study's aims and research questions, outlining your objectives and methods; highlight the key findings, and underscore the main implications—all in one self-contained paragraph.

\\section{Methods}

Describe your methodology here.

\\section{Results}

Present your findings here.

\\section{Conclusion}

Summarize your work and its implications.

\\end{document}`;

  const lines = latexCode.split('\n');

  const highlightLatex = (line: string) => {
    // Basic LaTeX syntax highlighting
    return line
      .replace(/(\\[a-zA-Z]+)/g, '<span style="color: #2262c6; font-weight: 500;">$1</span>')
      .replace(/(\{[^}]*\})/g, '<span style="color: #059669;">$1</span>')
      .replace(/(\[[^\]]*\])/g, '<span style="color: #7c3aed;">$1</span>')
      .replace(/(%.+)/g, '<span style="color: #6b7280; font-style: italic;">$1</span>');
  };

  return (
    <div className="flex-1 flex flex-col">
      {/* Code Editor Toolbar */}
      <div className="border-b border-gray-200 p-2 bg-white">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-1">
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Undo className="w-4 h-4" />
            </button>
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Redo className="w-4 h-4" />
            </button>
            
            <div className="w-px h-6 bg-gray-200 mx-2" />
            
            <button className="flex items-center space-x-1 px-3 py-1 text-sm text-gray-600 hover:bg-gray-100 rounded transition-colors">
              <span>Normal text</span>
              <ChevronDown className="w-3 h-3" />
            </button>
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Bold className="w-4 h-4" />
            </button>
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Italic className="w-4 h-4" />
            </button>
            
            <div className="w-px h-6 bg-gray-200 mx-2" />
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Sigma className="w-4 h-4" />
            </button>
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Table className="w-4 h-4" />
            </button>
            
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <MoreHorizontal className="w-4 h-4" />
            </button>
          </div>
          
          <div className="flex items-center space-x-2">
            <button className="w-8 h-8 p-0 flex items-center justify-center hover:bg-gray-100 rounded transition-colors">
              <Settings className="w-4 h-4" />
            </button>
            
            <button className="flex items-center space-x-1 px-3 py-1 text-sm text-gray-600 hover:bg-gray-100 rounded transition-colors">
              <Edit3 className="w-4 h-4" />
              <span>Editing</span>
              <ChevronDown className="w-3 h-3" />
            </button>
          </div>
        </div>
      </div>
      
      {/* Code Editor Area */}
      <div className="flex-1 flex bg-white">
        <div className="w-12 bg-gray-50 border-r border-gray-200 py-2 text-right pr-2 text-xs text-gray-500 font-mono">
          {lines.map((_, index) => (
            <div key={index} className="h-6 leading-6">
              {index + 1}
            </div>
          ))}
        </div>
        
        <div className="flex-1 p-4 font-mono text-sm overflow-auto">
          <pre className="whitespace-pre-wrap">
            {lines.map((line, index) => (
              <div key={index} className="h-6 leading-6">
                <span dangerouslySetInnerHTML={{ __html: highlightLatex(line) }} />
              </div>
            ))}
          </pre>
        </div>
      </div>
    </div>
  );
}