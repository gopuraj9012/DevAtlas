using System;
using System.Web;

namespace Shop.WebForms
{
    public class Global : HttpApplication
    {
        protected void Application_Start(object sender, EventArgs e)
        {
            Application["Messages"] = 0;
        }
    }
}
