using System.ServiceModel;
using System.ServiceModel.Web;

namespace Calc.Web.Services
{
    [ServiceContract]
    public interface IStatus
    {
        [OperationContract]
        [WebGet(UriTemplate = "ping", ResponseFormat = WebMessageFormat.Json)]
        string Ping();
    }
}
